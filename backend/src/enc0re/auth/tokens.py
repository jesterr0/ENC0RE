"""Personal API tokens: bearer tokens for /api/v1, read-only unless made with write scope.

A token is `pt_` plus 32 random bytes (base64url). It is shown once when
created; the database stores only its SHA-256, like sessions and source
tokens. Revoking a token deletes its row, and so does deactivating its owner.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from enc0re.models import ApiToken, User

PREFIX = "pt_"
MAX_PER_MEMBER = 5
# last_used_at is written at most this often per token, not on every request.
TOUCH_INTERVAL = timedelta(minutes=1)


class TooManyTokens(Exception):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(db: Session, user: User, name: str, scope: str = "read") -> tuple[str, ApiToken]:
    """Create a named token for `user`. Raises TooManyTokens past MAX_PER_MEMBER."""
    # Lock the member's row so two concurrent creates can't both pass the count.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    count = db.scalar(select(func.count()).select_from(ApiToken).where(ApiToken.user_id == user.id))
    if count >= MAX_PER_MEMBER:
        raise TooManyTokens
    token = PREFIX + secrets.token_urlsafe(32)
    row = ApiToken(user_id=user.id, name=name, token_hash=_hash(token), scope=scope)
    db.add(row)
    db.flush()
    return token, row


def find_token(db: Session, token: str) -> ApiToken | None:
    """The live token for a bearer value, or None. Records when it was last used."""
    if not token.startswith(PREFIX):
        return None
    row = db.scalar(select(ApiToken).where(ApiToken.token_hash == _hash(token)))
    if row is None or not row.user.is_active:
        return None
    now = datetime.now(UTC)
    if row.last_used_at is None or now - row.last_used_at > TOUCH_INTERVAL:
        row.last_used_at = now
        row.user.last_seen_at = now
    return row


def list_tokens(db: Session, user_id: int) -> list[ApiToken]:
    return list(
        db.scalars(
            select(ApiToken)
            .where(ApiToken.user_id == user_id)
            .order_by(ApiToken.created_at, ApiToken.id)
        )
    )


def revoke_token(db: Session, user_id: int, token_id: int) -> bool:
    """Delete one of `user_id`'s tokens. False when it has no such token."""
    result = db.execute(
        delete(ApiToken).where(ApiToken.id == token_id, ApiToken.user_id == user_id)
    )
    return result.rowcount > 0


def revoke_all_tokens(db: Session, user_id: int) -> None:
    db.execute(delete(ApiToken).where(ApiToken.user_id == user_id))
