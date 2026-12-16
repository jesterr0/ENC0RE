"""Process one pending sighting: decide, record the release, complete the claim.

Everything happens in the caller's transaction. The sighting row is locked
FOR UPDATE SKIP LOCKED, so two workers never process the same sighting, and
a sighting that is no longer pending (already processed, or changed by a
replay meanwhile) is skipped.
"""

from __future__ import annotations

from sqlalchemy import func, select, text, update
from sqlalchemy.orm import Session

from enc0re import ops
from enc0re.matching.complete import complete_claim
from enc0re.matching.match import Decision, Facts, Unit, decide
from enc0re.models import Release, ReleaseSource, Sighting, User

UPSERT_RELEASE = text(
    """
    INSERT INTO release AS r (media_type, tmdb_id, season_number, variant_key, title_snapshot,
                              name, name_key, group_tag, published_at)
    VALUES (:media_type, :tmdb_id, :season_number, :variant_key, :title,
            :name, :name_key, :group_tag, :published_at)
    ON CONFLICT (name_key) DO UPDATE
        SET published_at = least(r.published_at, excluded.published_at)
    RETURNING id, media_type, tmdb_id, season_number, variant_key
    """
)


def _record_release(db: Session, decision: Decision, sighting: Sighting) -> int | None:
    """Create or join the release. None when the name belongs to other work."""
    unit = decision.unit
    if decision.move_release and decision.release_id is not None:
        db.execute(
            update(Release)
            .where(Release.id == decision.release_id)
            .values(
                media_type=unit.media_type,
                tmdb_id=unit.tmdb_id,
                season_number=unit.season_number,
                variant_key=unit.variant_key,
                title_snapshot=decision.title or sighting.raw_name,
            )
        )
    row = db.execute(
        UPSERT_RELEASE,
        {
            "media_type": unit.media_type,
            "tmdb_id": unit.tmdb_id,
            "season_number": unit.season_number,
            "variant_key": unit.variant_key,
            "title": decision.title or sighting.raw_name,
            "name": sighting.raw_name,
            "name_key": decision.name_key,
            "group_tag": decision.evidence.group,
            "published_at": sighting.published_at,
        },
    ).one()
    # A concurrent sighting may have bound this name to other work first.
    return row.id if Unit(*row[1:]) == unit else None


def _mode(source: ReleaseSource, sighting: Sighting) -> str:
    """How to match this sighting: its source's mode, or trusted once confirmed."""
    if sighting.confirmed_at is not None:
        return "trusted"
    if source.mode == "trusted" and not source.enabled:
        # A disabled source's queued sightings no longer complete on their own.
        return "review"
    return source.mode


def process_sighting(db: Session, sighting_id: int) -> Decision | None:
    sighting = db.scalar(
        select(Sighting)
        .where(
            Sighting.id == sighting_id,
            Sighting.match_status == "pending",
            # Withdrawn while queued: never matched (docs/scope/withdrawn-sightings.md).
            Sighting.withdrawn_at.is_(None),
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if sighting is None:
        return None
    source = db.get(ReleaseSource, sighting.source_id)
    confirmer = db.get(User, sighting.confirmed_by) if sighting.confirmed_by else None
    resolved_by = (sighting.resolved_evidence or {}).get("by")
    resolver = db.get(User, resolved_by) if resolved_by else None
    mode = _mode(source, sighting)
    decision = decide(
        db,
        Facts(
            raw_name=sighting.raw_name,
            published_at=sighting.published_at,
            evidence=sighting.evidence,
            external_ids=sighting.external_ids,
            mode=mode,
            resolved=sighting.resolved_evidence,
        ),
    )

    release_id = None
    # A review-mode sighting records nothing until a manager confirms it.
    if decision.unit is not None and decision.reason not in (
        "release_conflict",
        "untrusted_source",
    ):
        release_id = _record_release(db, decision, sighting)
        if release_id is None:
            decision.status, decision.reason, decision.claim_id = (
                "ignored" if mode == "observe" else "unresolved",
                "release_conflict",
                None,
            )

    if decision.complete:
        claim = complete_claim(
            db,
            decision.claim_id,
            mode="automatic",
            reason=f"Matched {sighting.raw_name} from {source.label}"
            + (
                f", resolved by {resolver.username}."
                if resolver
                else f", confirmed by {confirmer.username}."
                if confirmer
                else "."
            ),
            release=db.get(Release, release_id),
            sighting=sighting,
        )
        if claim is None:
            # Closed or changed to a different unit since decide() looked.
            decision.reason = "claim_closed"

    sighting.match_status = decision.status
    sighting.match_reason = decision.reason
    sighting.match_detail = decision.detail
    sighting.parsed = decision.evidence.to_json()
    sighting.release_id = release_id
    sighting.claim_id = decision.claim_id
    sighting.matched_at = func.now()
    sighting.last_error = None
    db.flush()
    if decision.status == "unresolved":
        ops.report_review(db, sighting, source, decision)
    return decision
