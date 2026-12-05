"""Writing consumer events (docs/contracts/completion-event.md).

`publish()` adds an `outbox_event` row in the caller's transaction, so an
event exists exactly when the claim change it describes commits. The worker
delivers it (enc0re.events). Every claim event carries the same `claim` object;
each type adds its own section.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.event_types import EVENT_TYPES
from enc0re.models import CatalogTitle, Claim, OutboxEvent, User


def iso(value: datetime | None) -> str | None:
    # Events are always in UTC, whatever the database session's time zone.
    return value.astimezone(UTC).isoformat() if value else None


def username(db: Session, user_id: int | None) -> str | None:
    return db.scalar(select(User.username).where(User.id == user_id)) if user_id else None


def title_year(db: Session, media_type: str, tmdb_id: int) -> int | None:
    """The catalog's year: a movie's release year, a series' first air year."""
    released = db.scalar(
        select(CatalogTitle.release_date).where(
            CatalogTitle.media_type == media_type, CatalogTitle.tmdb_id == tmdb_id
        )
    )
    return released.year if released else None


def claim_section(db: Session, claim: Claim) -> dict:
    return {
        "id": claim.id,
        "member": username(db, claim.member_id),
        "media_type": claim.media_type,
        "tmdb_id": claim.tmdb_id,
        "season_number": claim.season_number,
        "variant_key": claim.variant_key,
        "title": claim.title_snapshot,
        "year": title_year(db, claim.media_type, claim.tmdb_id),
        "created_at": iso(claim.created_at),
        "expires_at": iso(claim.expires_at),
    }


def publish(db: Session, claim: Claim, event_type: str, **sections: object) -> OutboxEvent:
    """Add one event about `claim`. `occurred_at` is the transaction's time."""
    return publish_event(
        db, event_type, claim_id=claim.id, claim=claim_section(db, claim), **sections
    )


def publish_event(
    db: Session, event_type: str, *, claim_id: int | None = None, **sections: object
) -> OutboxEvent:
    """Add one event of `event_type` with the given top-level sections. Events
    that aren't about a claim (contract 1.2, e.g. tool.released) carry no `claim`."""
    version, _contract = EVENT_TYPES[event_type]
    payload = {
        "type": event_type,
        "version": version,
        "occurred_at": iso(db.scalar(select(func.now()))),
        **sections,
    }
    event = OutboxEvent(type=event_type, version=version, claim_id=claim_id, payload=payload)
    db.add(event)
    db.flush()
    # The payload carries its own id so consumers see one self-contained document.
    event.payload = {"event_id": str(event.id), **payload}
    db.flush()
    return event
