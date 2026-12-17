"""Server-side login sessions.

The cookie carries a random token. The database stores only its SHA-256, so a
leaked database dump cannot be replayed as cookies. Each session also has a
CSRF token that the frontend sends back in the X-CSRF-Token header.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from enc0re.config import get_config
from enc0re.models import User, UserSession

TOUCH_INTERVAL = timedelta(minutes=5)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User, days: int) -> tuple[str, UserSession]:
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session = UserSession(
        token_hash=_hash(token),
        csrf_token=secrets.token_urlsafe(32),
        user_id=user.id,
        expires_at=now + timedelta(days=days),
        last_seen_at=now,
    )
    db.add(session)
    user.last_login_at = now
    user.last_seen_at = now
    # Signed in: they have their password, so an open reset request is moot.
    user.reset_requested_at = None
    db.flush()
    return token, session


def find_session(db: Session, token: str | None) -> UserSession | None:
    """Return the live session for a cookie token, extending it while in use."""
    if not token:
        return None
    session = db.scalar(select(UserSession).where(UserSession.token_hash == _hash(token)))
    if session is None:
        return None
    now = datetime.now(UTC)
    if session.expires_at <= now or not session.user.is_active:
        db.delete(session)
        db.flush()
        return None
    if now - session.last_seen_at > TOUCH_INTERVAL:
        # Renewal must preserve the idle window and cap inflated legacy sessions.
        lifetime = min(
            session.expires_at - session.last_seen_at,
            timedelta(days=get_config().session_days),
        )
        session.last_seen_at = now
        session.expires_at = now + lifetime
        session.user.last_seen_at = now
    return session


def rotate_session_token(session: UserSession) -> str:
    """Replace a session cookie without changing its CSRF token or expiry."""
    token = secrets.token_urlsafe(32)
    session.token_hash = _hash(token)
    return token


def end_session(db: Session, session: UserSession) -> None:
    db.delete(session)
    db.flush()


def end_all_sessions(db: Session, user_id: int) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id == user_id))


def end_other_sessions(db: Session, user_id: int, keep_id: int) -> None:
    """Sign the member out everywhere except the session `keep_id`."""
    db.execute(delete(UserSession).where(UserSession.user_id == user_id, UserSession.id != keep_id))
