"""Completing a claim: one transaction, at most once.

`complete_claim()` locks the claim row FOR UPDATE and only proceeds while it is
active. Two sightings of one release racing for the same claim therefore
serialise on the row lock; the second sees `completed` and stops. The state
change, the `completed` claim event, and the outbox event are written in the
caller's transaction, so they commit (or roll back) together.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from claims.claiming import _event
from claims.models import Claim, OutboxEvent, Release, ReleaseSource, Sighting, User

EVENT_TYPE = "claim.completed"
EVENT_VERSION = 1


def _iso(value: datetime | None) -> str | None:
    # Events are always in UTC, whatever the database session's time zone.
    return value.astimezone(UTC).isoformat() if value else None


def _payload(
    db: Session,
    claim: Claim,
    *,
    mode: str,
    reason: str | None,
    actor: User | None,
    release: Release | None,
    sighting: Sighting | None,
) -> dict:
    member = db.scalar(select(User.username).where(User.id == claim.member_id))
    source = db.get(ReleaseSource, sighting.source_id) if sighting else None
    return {
        "type": EVENT_TYPE,
        "version": EVENT_VERSION,
        "occurred_at": _iso(claim.closed_at),
        "claim": {
            "id": claim.id,
            "member": member,
            "media_type": claim.media_type,
            "tmdb_id": claim.tmdb_id,
            "season_number": claim.season_number,
            "variant_key": claim.variant_key,
            "title": claim.title_snapshot,
            "created_at": _iso(claim.created_at),
        },
        "completion": {
            "mode": mode,
            "reason": reason,
            "actor": actor.username if actor else None,
        },
        "release": {"id": release.id, "name": release.name} if release else None,
        "sighting": (
            {
                "id": sighting.id,
                "source": source.name if source else None,
                "source_item_id": sighting.source_item_id,
                "published_at": _iso(sighting.published_at),
                "url": sighting.url,
            }
            if sighting
            else None
        ),
    }


def complete_claim(
    db: Session,
    claim_id: int,
    *,
    mode: str,
    reason: str | None,
    actor: User | None = None,
    release: Release | None = None,
    sighting: Sighting | None = None,
) -> Claim | None:
    """Complete an active claim. Returns None when it is no longer active."""
    claim = db.scalar(
        select(Claim)
        .where(Claim.id == claim_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if claim is None or claim.state != "active":
        return None
    claim.state = "completed"
    claim.closed_at = func.now()
    claim.closed_by_id = actor.id if actor else None
    claim.close_reason = reason
    claim.completion_mode = mode
    claim.completed_release_id = release.id if release else None
    claim.completed_sighting_id = sighting.id if sighting else None
    db.flush()
    db.refresh(claim)
    _event(db, claim, "completed", actor.id if actor else None, reason)

    payload = _payload(
        db, claim, mode=mode, reason=reason, actor=actor, release=release, sighting=sighting
    )
    event = OutboxEvent(type=EVENT_TYPE, version=EVENT_VERSION, claim_id=claim.id, payload=payload)
    db.add(event)
    db.flush()
    # The payload carries its own id so consumers see one self-contained document.
    event.payload = {"event_id": str(event.id), **payload}
    db.flush()
    return claim
