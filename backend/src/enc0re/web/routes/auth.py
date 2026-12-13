"""First-run setup, login, logout, and the current user."""

import math
import secrets
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from enc0re import activity, forum
from enc0re.auth.access import end_member_logins, lock_member_access, revoke_member_credentials
from enc0re.auth.links import consume_link, find_usable_link
from enc0re.auth.passwords import (
    hash_password,
    needs_rehash,
    password_problem,
    verify_password,
)
from enc0re.auth.sessions import create_session, end_session
from enc0re.auth.totp import check_second_factor, create_challenge, find_challenge, setup_required
from enc0re.avatars import avatar_url
from enc0re.config import get_config
from enc0re.models import User, UserSession
from enc0re.models.users import EMAIL_PATTERN, USERNAME_PATTERN, InviteRole, Role
from enc0re.settings import get_setting, nav_hidden, set_setting
from enc0re.theming import DateFormat, appearance
from enc0re.tools import acknowledgments as tools_acknowledgments
from enc0re.tools import enabled as tools_enabled
from enc0re.tools import outdated_counts
from enc0re.tracker_requests import any_requests, open_count
from enc0re.web.deps import CurrentSession, CurrentUser, Db, lock_live_session, set_session_cookie

router = APIRouter(tags=["auth"])


class UserOut(BaseModel):
    id: int
    username: str
    role: Role
    avatar_url: str | None = None


class Appearance(BaseModel):
    theme_id: int | None
    color_scheme: str | None
    css_url: str | None
    seasonal_effects: bool = True
    time_zone: str | None = None
    date_format: DateFormat | None = None


class MeOut(BaseModel):
    user: UserOut | None
    # The member's own theme, scheme and personal CSS; None when logged out.
    appearance: Appearance | None = None
    csrf_token: str | None
    needs_setup: bool
    group_name: str
    # Optional modules that are switched on (navigation shows them).
    contribution_enabled: bool = False
    tools_enabled: bool = False
    # Tools: whether members tick "I'm up to date", and the member's own counts
    # for the nav badge (0 when off or logged out).
    tools_acknowledgments: bool = False
    tools_outdated: int = 0
    tools_important_outdated: int = 0
    # Forum: on, whether the member moderates it, topics with posts they haven't seen.
    forum_enabled: bool = False
    forum_moderator: bool = False
    forum_unread: int = 0
    # Two-factor login (docs/scope/two-factor.md): on for this member, and whether
    # the group requires it of them while it's off (every other page is then closed).
    two_factor_enabled: bool = False
    two_factor_setup_required: bool = False
    # Tracker requests (docs/scope/request-sources.md): a source has sent some (the
    # nav link shows), how many are open (its count), and whether Browse shows the strip.
    requests_enabled: bool = False
    requests_open: int = 0
    requests_strip: bool = False
    # Header links a manager hid from members (the header ignores it for managers).
    nav_hidden: list[str] = []
    # Admins: members who asked for a password reset from the sign-in page.
    reset_requests: int = 0


class ChallengeOut(BaseModel):
    """The password was right and the member has two-factor on: send a code with
    this challenge to POST /api/auth/login/two-factor. No session yet."""

    two_factor: Literal[True] = True
    challenge: str


class TwoFactorLoginIn(BaseModel):
    challenge: str = Field(max_length=128)
    code: str = Field(max_length=32)


class SetupIn(BaseModel):
    setup_token: str = Field(default="", max_length=512)
    group_name: str = Field(min_length=1, max_length=100)
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str


class ResetRequestIn(BaseModel):
    username: str = Field(max_length=64)


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id, username=user.username, role=user.role, avatar_url=avatar_url(user))


def _needs_setup(db: Db) -> bool:
    return db.scalar(select(func.count()).select_from(User)) == 0


@router.get("/session", response_model=MeOut)
def get_session(db: Db, session: CurrentSession) -> MeOut:
    """Everything the frontend needs on load. Never fails for anonymous users."""
    return MeOut(
        user=_user_out(session.user) if session else None,
        appearance=Appearance(**appearance(db, session.user)) if session else None,
        csrf_token=session.csrf_token if session else None,
        needs_setup=_needs_setup(db),
        group_name=get_setting(db, "group.name"),
        **_modules(db, session.user if session else None),
    )


def _modules(db: Db, user: User | None) -> dict:
    """MeOut's optional-module fields: which modules are on, and the member's
    counts for the nav badges."""
    acks = tools_acknowledgments(db)
    outdated, important = outdated_counts(db, user.id) if acks and user else (0, 0)
    forum_on = forum.enabled(db)
    has_requests = bool(user) and any_requests(db)
    open_requests = open_count(db) if has_requests else 0
    reader = forum.viewer(db, user) if forum_on and user else None
    return {
        "contribution_enabled": bool(get_setting(db, "contribution.enabled")),
        "tools_enabled": tools_enabled(db),
        "tools_acknowledgments": acks,
        "tools_outdated": outdated,
        "tools_important_outdated": important,
        "forum_enabled": forum_on,
        "forum_moderator": bool(reader and reader.moderator),
        "forum_unread": forum.unread_count(db, reader) if reader else 0,
        "two_factor_enabled": bool(user and user.two_factor_enabled),
        "two_factor_setup_required": bool(user and setup_required(db, user)),
        "requests_enabled": has_requests,
        "requests_open": open_requests,
        "requests_strip": bool(open_requests and get_setting(db, "requests.strip")),
        "nav_hidden": nav_hidden(db) if user else [],
        "reset_requests": _reset_requests(db) if user and user.is_admin else 0,
    }


def _reset_requests(db: Db) -> int:
    return db.scalar(
        select(func.count()).where(User.reset_requested_at.is_not(None), User.is_active.is_(True))
    )


def _signed_in(db: Db, user: User, response: Response) -> MeOut:
    """Start a session for `user`, commit, set the cookie and answer as /session does."""
    token, session = create_session(db, user, get_config().session_days)
    db.commit()
    set_session_cookie(response, token)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=get_setting(db, "group.name"),
        **_modules(db, user),
    )


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _check_limit(limiter, key: str) -> None:
    if (wait := limiter.retry_after(key)) is not None:
        minutes = math.ceil(wait / 60)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed logins. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )


@router.post("/setup", response_model=MeOut, status_code=status.HTTP_201_CREATED)
def first_run_setup(body: SetupIn, db: Db, response: Response) -> MeOut:
    """Create the first Admin. Disabled once any user exists."""
    # Serialize concurrent setup attempts; the loser sees needs_setup == False.
    lock_member_access(db)
    if not _needs_setup(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Setup has already been completed.")
    expected = get_config().setup_token
    if not expected or not secrets.compare_digest(expected.encode(), body.setup_token.encode()):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Browser setup requires the operator setup token."
        )
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user = User(username=body.username, password_hash=hash_password(body.password), role="admin")
    db.add(user)
    db.flush()
    activity.record(db, None, "member.admin_created", activity.member_target(user))
    set_setting(db, "group.name", body.group_name.strip(), actor_id=user.id)
    token, session = create_session(db, user, get_config().session_days)
    db.commit()
    set_session_cookie(response, token)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=body.group_name.strip(),
        **_modules(db, user),
    )


@router.post("/auth/login", response_model=MeOut | ChallengeOut)
def login(body: LoginIn, request: Request, db: Db, response: Response) -> MeOut | ChallengeOut:
    # Failed logins are limited per client address (web/security.py); checked
    # before hashing, so a blocked address costs no Argon2 work either.
    limiter = request.app.state.login_limiter
    address = _client(request)
    _check_limit(limiter, address)
    # A cookie on a login request may have scheduled a session renewal.
    # Wait until after the account lock before writing it.
    with db.no_autoflush:
        user = db.scalar(select(User).where(func.lower(User.username) == body.username.lower()))
    verified_hash = user.password_hash if user else None
    ok = verify_password(verified_hash, body.password)
    if not ok or user is None or not user.is_active:
        limiter.fail(address)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password.")
    lock_member_access(db)
    db.refresh(user)
    if user.password_hash != verified_hash or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password.")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    if user.two_factor_enabled:
        # The address's failures are cleared only once the code is right too, so a
        # known password can't be used to reset the count between code guesses.
        challenge = create_challenge(db, user)
        db.commit()
        return ChallengeOut(challenge=challenge)
    limiter.clear(address)
    return _signed_in(db, user, response)


@router.post("/auth/reset-request", status_code=status.HTTP_202_ACCEPTED)
def request_password_reset(body: ResetRequestIn, request: Request, db: Db) -> None:
    """Ask the Admins for a reset link (they send it themselves; nothing is emailed).

    The answer is the same whether or not the account exists, so it can't be used
    to find usernames. Every request counts against the address's limit."""
    limiter = request.app.state.reset_request_limiter
    address = _client(request)
    if (wait := limiter.retry_after(address)) is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many reset requests. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    limiter.fail(address)
    user = db.scalar(select(User).where(func.lower(User.username) == body.username.strip().lower()))
    # A repeat keeps the first time, so Admins see how long they've been waiting.
    if user is not None and user.is_active and user.reset_requested_at is None:
        user.reset_requested_at = func.now()
        db.commit()


@router.post("/auth/login/two-factor", response_model=MeOut)
def login_two_factor(body: TwoFactorLoginIn, request: Request, db: Db, response: Response) -> MeOut:
    """The second step of a login: an authenticator code or a recovery code.

    A wrong code counts as a failed login for the address and for the account."""
    limiter = request.app.state.login_limiter
    address = _client(request)
    _check_limit(limiter, address)
    lock_member_access(db)
    challenge = find_challenge(db, body.challenge)
    if challenge is None:
        db.commit()  # keep the deletion of a spent or expired challenge
        raise HTTPException(
            status.HTTP_410_GONE, "This sign-in has expired. Enter your password again."
        )
    user = challenge.user
    account = f"user:{user.id}"
    _check_limit(limiter, account)
    if not check_second_factor(db, user, body.code):
        challenge.attempts += 1
        limiter.fail(address)
        limiter.fail(account)
        db.commit()  # the attempt counts even though the request fails
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "That code isn't right.")
    db.delete(challenge)
    limiter.clear(address)
    limiter.clear(account)
    return _signed_in(db, user, response)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(db: Db, session: CurrentSession, _user: CurrentUser, response: Response) -> None:
    if session is not None:
        end_session(db, session)
        db.commit()
    response.delete_cookie(get_config().session_cookie_name, path="/")


class ContactEmailOut(BaseModel):
    email: str | None


class ContactEmailIn(ContactEmailOut):
    email: str | None = Field(max_length=254, pattern=EMAIL_PATTERN)
    current_password: SecretStr


class ChangePasswordIn(BaseModel):
    current_password: SecretStr
    new_password: SecretStr


def _confirm_account_password(
    request: Request, db: Db, user: User, session: UserSession, password: str
) -> None:
    lock_live_session(request, db, user, session)
    limiter = request.app.state.login_limiter
    address = _client(request)
    _check_limit(limiter, address)
    if len(password) > 1024 or not verify_password(user.password_hash, password):
        limiter.fail(address)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password isn't right.")


@router.get("/account/email", response_model=ContactEmailOut)
def get_contact_email(user: CurrentUser) -> ContactEmailOut:
    return ContactEmailOut(email=user.email)


@router.put("/account/email", response_model=ContactEmailOut)
def update_contact_email(
    body: ContactEmailIn, request: Request, db: Db, user: CurrentUser, session: CurrentSession
) -> ContactEmailOut:
    _confirm_account_password(request, db, user, session, body.current_password.get_secret_value())
    if body.email != user.email:
        user.email = body.email
        activity.record(db, user, "member.email_changed", activity.member_target(user))
    return ContactEmailOut(email=user.email)


@router.put("/account/password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    body: ChangePasswordIn, request: Request, db: Db, user: CurrentUser, session: CurrentSession
) -> None:
    new_password = body.new_password.get_secret_value()
    if problem := password_problem(new_password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    _confirm_account_password(request, db, user, session, body.current_password.get_secret_value())
    user.password_hash = hash_password(new_password)
    end_member_logins(db, user, keep_session_id=session.id)
    activity.record(db, user, "member.password_changed", activity.member_target(user))


# ---------------------------------------------------------------- one-time links

LINK_GONE = "This link is invalid, already used, or expired. Ask staff for a new one."


class LinkInfoOut(BaseModel):
    kind: str
    role: InviteRole | None
    username: str | None
    group_name: str


class AcceptInviteIn(BaseModel):
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str


class ResetPasswordIn(BaseModel):
    password: str


@router.get("/links/{token}", response_model=LinkInfoOut)
def link_info(token: str, db: Db) -> LinkInfoOut:
    """What a link is for, so the page can show the right form. Does not consume it."""
    link = find_usable_link(db, token)
    if link is None:
        raise HTTPException(status.HTTP_410_GONE, LINK_GONE)
    username = db.get(User, link.user_id).username if link.user_id else None
    return LinkInfoOut(
        kind=link.kind, role=link.role, username=username, group_name=get_setting(db, "group.name")
    )


@router.post("/invites/accept/{token}", response_model=MeOut, status_code=status.HTTP_201_CREATED)
def accept_invite(token: str, body: AcceptInviteIn, db: Db, response: Response) -> MeOut:
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    lock_member_access(db)
    link = consume_link(db, token, "invite")
    if link is None:
        raise HTTPException(status.HTTP_410_GONE, LINK_GONE)
    taken = db.scalar(select(User.id).where(func.lower(User.username) == body.username.lower()))
    if taken:
        # Raising rolls back the transaction, so the invite stays usable.
        raise HTTPException(status.HTTP_409_CONFLICT, "That username is taken.")
    user = User(username=body.username, password_hash=hash_password(body.password), role=link.role)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "That username is taken.") from None
    link.used_by_id = user.id
    token_value, session = create_session(db, user, get_config().session_days)
    db.commit()
    set_session_cookie(response, token_value)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=get_setting(db, "group.name"),
        **_modules(db, user),
    )


@router.post("/password-reset/{token}", response_model=MeOut | ChallengeOut)
def reset_password(
    token: str, body: ResetPasswordIn, db: Db, response: Response
) -> MeOut | ChallengeOut:
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    lock_member_access(db)
    link = consume_link(db, token, "password_reset")
    if link is None:
        raise HTTPException(status.HTTP_410_GONE, LINK_GONE)
    user = db.get(User, link.user_id)
    if not user.is_active:
        raise HTTPException(status.HTTP_410_GONE, LINK_GONE)
    user.password_hash = hash_password(body.password)
    link.used_by_id = user.id
    revoke_member_credentials(db, user)
    if user.two_factor_enabled:
        # A reset link sets the password; it never stands in for the second factor.
        challenge = create_challenge(db, user)
        db.commit()
        return ChallengeOut(challenge=challenge)
    return _signed_in(db, user, response)
