"""Completing a claim: one transaction, at most once.

`complete_claim()` locks the claim row FOR UPDATE and only proceeds while it is
active. Two sightings of one release racing for the same claim therefore
serialise on the row lock; the second sees `completed` and stops. The state
change, the `completed` claim event, the contribution entry and the outbox
event are written in the caller's transaction, so they commit (or roll back) together.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.claiming import _event, _with_reason, describe_claim, notify_owner
from enc0re.contribution import award, episode_count
from enc0re.event_types import CLAIM_COMPLETED
from enc0re.models import Claim, Release, ReleaseSource, Sighting, User
from enc0re.outbox import iso, publish


def _sections(
    db: Session,
    claim: Claim,
    *,
    mode: str,
    reason: str | None,
    actor: User | None,
    release: Release | None,
    sighting: Sighting | None,
) -> dict:
    source = db.get(ReleaseSource, sighting.source_id) if sighting else None
    return {
        "completion": {
            "mode": mode,
            "reason": reason,
            "actor": actor.username if actor else None,
            # Contract 1.3: the catalog's count for the season at completion
            # (decision 0002: display only); null for a movie or an unknown count.
            "episode_count": (
                episode_count(db, claim.tmdb_id, claim.season_number)
                if claim.season_number is not None
                else None
            ),
        },
        "release": {"id": release.id, "name": release.name} if release else None,
        "sighting": (
            {
                "id": sighting.id,
                "source": source.name if source else None,
                "source_item_id": sighting.source_item_id,
                "published_at": iso(sighting.published_at),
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
    if mode == "automatic" and (
        release is None
        or (claim.media_type, claim.tmdb_id, claim.season_number, claim.variant_key)
        != (release.media_type, release.tmdb_id, release.season_number, release.variant_key)
    ):
        return None
    claim.clear_completion_request()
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
    # Contribution points commit with the completion (no-op when the module is off).
    award(db, claim)
    if mode == "manual" and actor is not None:
        notify_owner(
            db,
            claim,
            actor,
            kind="completed",
            title="Claim completed",
            message=_with_reason(
                f"{actor.username} marked your claim on {describe_claim(db, claim)} complete.",
                reason,
            ),
        )

    publish(
        db,
        claim,
        CLAIM_COMPLETED,
        **_sections(
            db, claim, mode=mode, reason=reason, actor=actor, release=release, sighting=sighting
        ),
    )
    return claim
