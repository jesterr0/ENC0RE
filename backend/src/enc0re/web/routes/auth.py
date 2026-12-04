"""First-run setup, login, logout, and the current user."""

import math

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from enc0re import forum
from enc0re.auth.links import consume_link, find_usable_link
from enc0re.auth.passwords import (
    hash_password,
    needs_rehash,
    password_problem,
    verify_password,
)
from enc0re.auth.sessions import create_session, end_all_sessions, end_session
from enc0re.avatars import avatar_url
from enc0re.config import get_config
from enc0re.models import User
from enc0re.settings import get_setting, set_setting
from enc0re.theming import appearance
from enc0re.tools import acknowledgments as tools_acknowledgments
from enc0re.tools import enabled as tools_enabled
from enc0re.tools import outdated_counts
from enc0re.web.deps import CurrentSession, CurrentUser, Db

router = APIRouter(tags=["auth"])

SETUP_LOCK_ID = 7_340_002
USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{2,64}$"


class UserOut(BaseModel):
    id: int
    username: str
    role: str
    avatar_url: str | None = None


class Appearance(BaseModel):
    theme_id: int | None
    color_scheme: str | None
    css_url: str | None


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


class SetupIn(BaseModel):
    group_name: str = Field(min_length=1, max_length=100)
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id, username=user.username, role=user.role, avatar_url=avatar_url(user))


def _set_cookie(response: Response, token: str) -> None:
    cfg = get_config()
    response.set_cookie(
        cfg.session_cookie_name,
        token,
        max_age=cfg.session_days * 86400,
        httponly=True,
        secure=cfg.secure_cookies,
        samesite="lax",
        path="/",
    )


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
    }


@router.post("/setup", response_model=MeOut, status_code=status.HTTP_201_CREATED)
def first_run_setup(body: SetupIn, db: Db, response: Response) -> MeOut:
    """Create the first manager. Disabled once any user exists."""
    # Serialize concurrent setup attempts; the loser sees needs_setup == False.
    db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": SETUP_LOCK_ID})
    if not _needs_setup(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Setup has already been completed.")
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user = User(username=body.username, password_hash=hash_password(body.password), role="manager")
    db.add(user)
    db.flush()
    set_setting(db, "group.name", body.group_name.strip(), actor_id=user.id)
    token, session = create_session(db, user, get_config().session_days)
    db.commit()
    _set_cookie(response, token)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=body.group_name.strip(),
        **_modules(db, user),
    )


@router.post("/auth/login", response_model=MeOut)
def login(body: LoginIn, request: Request, db: Db, response: Response) -> MeOut:
    # Failed logins are limited per client address (web/security.py); checked
    # before hashing, so a blocked address costs no Argon2 work either.
    limiter = request.app.state.login_limiter
    address = request.client.host if request.client else "unknown"
    if (wait := limiter.retry_after(address)) is not None:
        minutes = math.ceil(wait / 60)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many failed logins. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )
    user = db.scalar(select(User).where(func.lower(User.username) == body.username.lower()))
    ok = verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.is_active:
        limiter.fail(address)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password.")
    limiter.clear(address)
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    token, session = create_session(db, user, get_config().session_days)
    db.commit()
    _set_cookie(response, token)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=get_setting(db, "group.name"),
        **_modules(db, user),
    )


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(db: Db, session: CurrentSession, _user: CurrentUser, response: Response) -> None:
    if session is not None:
        end_session(db, session)
        db.commit()
    response.delete_cookie(get_config().session_cookie_name, path="/")


# ---------------------------------------------------------------- one-time links

LINK_GONE = "This link is invalid, already used, or expired. Ask a manager for a new one."


class LinkInfoOut(BaseModel):
    kind: str
    role: str | None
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
    _set_cookie(response, token_value)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=get_setting(db, "group.name"),
        **_modules(db, user),
    )


@router.post("/password-reset/{token}", response_model=MeOut)
def reset_password(token: str, body: ResetPasswordIn, db: Db, response: Response) -> MeOut:
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    link = consume_link(db, token, "password_reset")
    if link is None:
        raise HTTPException(status.HTTP_410_GONE, LINK_GONE)
    user = db.get(User, link.user_id)
    if not user.is_active:
        raise HTTPException(status.HTTP_410_GONE, LINK_GONE)
    user.password_hash = hash_password(body.password)
    link.used_by_id = user.id
    end_all_sessions(db, user.id)  # sign out everywhere else
    token_value, session = create_session(db, user, get_config().session_days)
    db.commit()
    _set_cookie(response, token_value)
    return MeOut(
        user=_user_out(user),
        appearance=Appearance(**appearance(db, user)),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=get_setting(db, "group.name"),
        **_modules(db, user),
    )
