"""Two-factor login on the Account page, and a manager's reset (docs/scope/two-factor.md).

Every route under /api/account/two-factor stays reachable while the group
requires two-factor of a member who hasn't set it up (web/deps.py)."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from enc0re import activity
from enc0re.auth import totp
from enc0re.auth.access import revoke_member_credentials
from enc0re.auth.passwords import verify_password
from enc0re.auth.sessions import rotate_session_token
from enc0re.models import User
from enc0re.settings import get_setting
from enc0re.web.deps import (
    Admin,
    CurrentSession,
    CurrentUser,
    Db,
    lock_live_session,
    require_admin,
    set_session_cookie,
)
from enc0re.web.security import FailureLimiter

router = APIRouter(tags=["two-factor"])


class TwoFactorOut(BaseModel):
    enabled: bool
    enabled_at: datetime | None
    recovery_codes_left: int
    # The account page warns below this many.
    recovery_codes_low: int = totp.RECOVERY_LOW
    # The group requires it of this member (so it can't be turned off).
    required: bool


class PasswordIn(BaseModel):
    password: str = Field(max_length=1024)


class ConfirmIn(BaseModel):
    code: str = Field(max_length=32)


class PasswordCodeIn(BaseModel):
    password: str = Field(max_length=1024)
    # An authenticator code, or (to turn it off) a recovery code.
    code: str = Field(max_length=32)


class EnrolmentOut(BaseModel):
    """Shown while setting up: the key as a QR code and as text."""

    secret: str
    uri: str
    qr_svg: str


class RecoveryCodesOut(BaseModel):
    """Shown once."""

    recovery_codes: list[str]
    status: TwoFactorOut


def _status(db: Db, user: User) -> TwoFactorOut:
    return TwoFactorOut(
        enabled=user.two_factor_enabled,
        enabled_at=user.totp_enabled_at,
        recovery_codes_left=totp.recovery_codes_left(db, user.id),
        required=totp.required_for(user, totp.required_level(db)),
    )


def _check_password(request: Request, user: User, password: str) -> None:
    """Confirm the member's password; failures count on the login limit."""
    limiter = request.app.state.login_limiter
    address = request.client.host if request.client else "unknown"
    if limiter.retry_after(address) is not None:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts.")
    if not verify_password(user.password_hash, password):
        limiter.fail(address)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password isn't right.")


def _factor_attempt(request: Request, user: User) -> tuple[FailureLimiter, str]:
    limiter = request.app.state.login_limiter
    key = f"two-factor-maintenance:{user.id}"
    if (wait := limiter.retry_after(key)) is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many verification attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    return limiter, key


def _check_factor(request: Request, db: Db, user: User, code: str, *, recovery: bool) -> None:
    limiter, key = _factor_attempt(request, user)
    ok = (
        totp.check_second_factor(db, user, code)
        if recovery
        else totp.is_code(code) and totp.check_code(db, user, code)
    )
    if not ok:
        limiter.fail(key)
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That code isn't right.")
    limiter.clear(key)


@router.get("/account/two-factor", response_model=TwoFactorOut)
def get_two_factor(db: Db, user: CurrentUser) -> TwoFactorOut:
    return _status(db, user)


@router.post("/account/two-factor", response_model=EnrolmentOut)
def start_two_factor(
    body: PasswordIn, request: Request, db: Db, user: CurrentUser, session: CurrentSession
) -> EnrolmentOut:
    """Step 1: a new key, kept as pending until a code from it is confirmed."""
    lock_live_session(request, db, user, session)
    if user.two_factor_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor login is already on.")
    _check_password(request, user, body.password)
    user.totp_pending_secret = totp.new_secret()
    issuer = get_setting(db, "branding.site_name") or get_setting(db, "group.name") or "Enc0re"
    uri = totp.otpauth_uri(user.totp_pending_secret, user.username, issuer)
    db.commit()
    return EnrolmentOut(secret=user.totp_pending_secret, uri=uri, qr_svg=totp.qr_svg(uri))


@router.post("/account/two-factor/confirm", response_model=RecoveryCodesOut)
def confirm_two_factor(
    body: ConfirmIn,
    db: Db,
    user: CurrentUser,
    session: CurrentSession,
    request: Request,
    response: Response,
) -> RecoveryCodesOut:
    """Step 2: a code from the pending key turns two-factor on. Other sessions end."""
    lock_live_session(request, db, user, session)
    if user.two_factor_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor login is already on.")
    if user.totp_pending_secret is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Start the setup again.")
    limiter, key = _factor_attempt(request, user)
    step = totp.matching_step(user.totp_pending_secret, body.code, None)
    if step is None:
        limiter.fail(key)
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "That code doesn't match. Check the time on your device and try the newest code.",
        )
    limiter.clear(key)
    codes = totp.turn_on(db, user, step)
    revoke_member_credentials(db, user, keep_session_id=session.id)
    token = rotate_session_token(session)
    db.commit()
    set_session_cookie(response, token)
    return RecoveryCodesOut(recovery_codes=codes, status=_status(db, user))


@router.post("/account/two-factor/recovery-codes", response_model=RecoveryCodesOut)
def renew_recovery_codes(
    body: PasswordCodeIn, request: Request, db: Db, user: CurrentUser, session: CurrentSession
) -> RecoveryCodesOut:
    """New recovery codes; the old ones stop working."""
    lock_live_session(request, db, user, session)
    if not user.two_factor_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor login is off.")
    _check_password(request, user, body.password)
    _check_factor(request, db, user, body.code, recovery=False)
    codes = totp.new_recovery_codes(db, user)
    db.commit()
    return RecoveryCodesOut(recovery_codes=codes, status=_status(db, user))


@router.delete("/account/two-factor", response_model=TwoFactorOut)
def turn_off_two_factor(
    body: PasswordCodeIn, request: Request, db: Db, user: CurrentUser, session: CurrentSession
) -> TwoFactorOut:
    lock_live_session(request, db, user, session)
    if not user.two_factor_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor login is off.")
    if totp.required_for(user, totp.required_level(db)):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The group requires two-factor login for your account."
        )
    _check_password(request, user, body.password)
    _check_factor(request, db, user, body.code, recovery=True)
    totp.turn_off(db, user)
    revoke_member_credentials(db, user, keep_session_id=session.id)
    db.commit()
    return _status(db, user)


@router.post("/members/{user_id}/two-factor/reset", status_code=status.HTTP_204_NO_CONTENT)
def reset_member_two_factor(
    user_id: int, db: Db, manager: Admin, request: Request, session: CurrentSession
) -> None:
    """A lost device: turn the member's two-factor off and sign them out everywhere.

    They set it up again at their next login if the group requires it."""
    lock_live_session(request, db, manager, session)
    require_admin(manager)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    if not user.two_factor_enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Two-factor login is off for this member.")
    totp.turn_off(db, user)
    revoke_member_credentials(db, user)
    activity.record(db, manager, "member.two_factor_reset", activity.member_target(user))
    db.commit()
