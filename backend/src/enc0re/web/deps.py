"""Request dependencies: database session, current user, CSRF, permissions."""

import secrets
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.auth.access import lock_member_access
from enc0re.auth.sessions import find_session
from enc0re.auth.totp import setup_required
from enc0re.config import get_config
from enc0re.db import get_sessionmaker
from enc0re.models import User, UserSession

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "X-CSRF-Token"


def get_db() -> Iterator[Session]:
    """One transaction per request: commit on success, roll back on error."""
    db = get_sessionmaker()()
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


Db = Annotated[Session, Depends(get_db)]


def set_session_cookie(response: Response, token: str) -> None:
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


def current_session(request: Request, db: Db) -> UserSession | None:
    cached = getattr(request.state, "user_session", ...)
    if cached is not ...:
        return cached
    token = request.cookies.get(get_config().session_cookie_name)
    session = find_session(db, token)
    request.state.user_session = session
    return session


CurrentSession = Annotated[UserSession | None, Depends(current_session)]


def csrf_protect(request: Request, session: CurrentSession) -> None:
    """Applied to every API route.

    Unsafe requests must carry X-CSRF-Token. With a session, it must equal the
    session's token. Without one (login, first-run setup), any value is
    accepted: a cross-site page cannot set a custom header without a CORS
    preflight, which this API never grants.
    """
    if request.method in SAFE_METHODS:
        return
    sent = request.headers.get(CSRF_HEADER, "")
    if not sent:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Missing CSRF token.")
    if session is not None and not secrets.compare_digest(sent, session.csrf_token):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid CSRF token.")


# Reachable while the group requires two-factor of a member who hasn't set it up
# (/api/session takes no CurrentUser, so it stays open too).
TWO_FACTOR_SETUP_PATHS = ("/api/auth/logout", "/api/account/two-factor")


def require_user(request: Request, db: Db, session: CurrentSession) -> User:
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
    user = session.user
    # Reading the policy must not flush a session touch before a mutation lock.
    with db.no_autoflush:
        needs_enrollment = not request.url.path.startswith(
            TWO_FACTOR_SETUP_PATHS
        ) and setup_required(db, user)
    if needs_enrollment:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            {
                "code": "two_factor_setup_required",
                "message": "The group requires two-factor login: set it up on your Account page.",
            },
        )
    return user


def lock_live_session(request: Request, db: Db, user: User, session: CurrentSession) -> None:
    """Serialize sensitive mutations with account and session revocation."""
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
    with db.no_autoflush:
        lock_member_access(db)
        live = db.scalar(
            select(UserSession.id)
            .where(
                UserSession.id == session.id,
                UserSession.token_hash == session.token_hash,
                UserSession.expires_at > func.clock_timestamp(),
            )
            .with_for_update(key_share=True)
        )
        if live is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
        db.refresh(user)
        if not user.is_active:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
        require_user(request, db, session)


CurrentUser = Annotated[User, Depends(require_user)]


def require_manager(user: CurrentUser) -> User:
    if not user.is_staff:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff permission required.")
    return user


Manager = Annotated[User, Depends(require_manager)]


def require_admin(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin permission required.")
    return user


Admin = Annotated[User, Depends(require_admin)]


def lock_staff_access(db: Db, user: User) -> None:
    """Recheck access after waiting for another account change to commit."""
    lock_member_access(db)
    db.refresh(user)
    if not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
    require_manager(user)
