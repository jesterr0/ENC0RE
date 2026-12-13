"""Invites and password-reset links (manager-issued, one-time)."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from enc0re.models import AccessLink, User

INVITE_MAX_DAYS = 30
RESET_MAX_HOURS = 72


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class IssuedLink:
    link: AccessLink
    token: str  # shown to the manager once; never stored


def issue_invite(
    db: Session, *, role: str, days: int, created_by: User, note: str | None = None
) -> IssuedLink:
    token = secrets.token_urlsafe(32)
    link = AccessLink(
        kind="invite",
        token_hash=_hash(token),
        role=role,
        note=note,
        created_by_id=created_by.id,
        expires_at=datetime.now(UTC) + timedelta(days=days),
    )
    db.add(link)
    db.flush()
    return IssuedLink(link, token)


def issue_password_reset(db: Session, *, user: User, hours: int, created_by: User) -> IssuedLink:
    """Issue a reset link. Older unused reset links for the same user are revoked,
    and the user's request for one (from the sign-in page) is answered."""
    now = datetime.now(UTC)
    user.reset_requested_at = None
    db.execute(
        update(AccessLink)
        .where(
            AccessLink.kind == "password_reset",
            AccessLink.user_id == user.id,
            AccessLink.used_at.is_(None),
            AccessLink.revoked_at.is_(None),
        )
        .values(revoked_at=now)
    )
    token = secrets.token_urlsafe(32)
    link = AccessLink(
        kind="password_reset",
        token_hash=_hash(token),
        user_id=user.id,
        created_by_id=created_by.id,
        expires_at=now + timedelta(hours=hours),
    )
    db.add(link)
    db.flush()
    return IssuedLink(link, token)


def find_usable_link(db: Session, token: str) -> AccessLink | None:
    """Look up a link without consuming it (to render the right form)."""
    link = db.scalar(select(AccessLink).where(AccessLink.token_hash == _hash(token)))
    if link is None or link.status(datetime.now(UTC)) != "pending":
        return None
    return link


def consume_link(db: Session, token: str, kind: str) -> AccessLink | None:
    """Mark a pending link used. Returns None if it is unknown, used, revoked, or expired.

    A single conditional UPDATE, so concurrent redemptions cannot both win. The
    caller's transaction decides: if it rolls back, the link stays usable.
    """
    return db.scalar(
        update(AccessLink)
        .where(
            AccessLink.token_hash == _hash(token),
            AccessLink.kind == kind,
            AccessLink.used_at.is_(None),
            AccessLink.revoked_at.is_(None),
            AccessLink.expires_at > func.now(),
        )
        .values(used_at=func.now())
        .returning(AccessLink)
    )
