"""The sighting queue: which sightings the worker (re)matches."""

from __future__ import annotations

from sqlalchemy import or_, update
from sqlalchemy.orm import Session

from claims.models import Sighting


def requeue(
    db: Session, *, statuses: tuple[str, ...] = ("unresolved", "ignored", "matched")
) -> int:
    """Send sightings back to matching, e.g. after a parser fix (`claims reparse`).

    A sighting that completed a claim is never requeued; neither is a dismissed
    one unless "dismissed" is listed explicitly.
    """
    result = db.execute(
        update(Sighting)
        .where(
            Sighting.match_status.in_(statuses),
            or_(Sighting.match_reason.is_(None), Sighting.match_reason != "completed"),
        )
        .values(
            match_status="pending",
            match_reason=None,
            match_detail=None,
            attempts=0,
            next_attempt_at=None,
            last_error=None,
        )
    )
    return result.rowcount
