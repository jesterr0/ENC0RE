"""Request dependencies: database session, current user, CSRF, permissions."""

import secrets
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from claims.auth.sessions import find_session
from claims.config import get_config
from claims.db import get_sessionmaker
from claims.models import User, UserSession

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


def require_user(session: CurrentSession) -> User:
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Login required.")
    return session.user


CurrentUser = Annotated[User, Depends(require_user)]


def require_manager(user: CurrentUser) -> User:
    if not user.is_manager:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Manager permission required.")
    return user


Manager = Annotated[User, Depends(require_manager)]
