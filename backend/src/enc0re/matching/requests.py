"""Matching for tracker requests (docs/scope/request-sources.md, "Matching").

A request is read like a sighting up to the variant, without the group-tag
check (a request carries no release group) and without any claim: the result
is the unit it asks for, stored on the request.

1. media identity   a manager's `title_set` first, else TMDb ID, else IMDb ID
                    through the catalog; disagreement -> review
2. scope            a movie, or one season of a series; an episode counts for
                    its season (and is marked); several seasons, no season, a
                    scope the group doesn't claim -> review
3. variant          one fit -> that variant (and cut/extra); nothing known or
                    several fits -> the whole title or season (variant NULL);
                    a variant the profile doesn't have -> review

`decide_request()` is read-only; `process_request()` stores the result.
`refresh_fulfilment()` then marks the open requests a counting release covers.
Requests never touch claims.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.orm import Session

from enc0re.db import session_scope
from enc0re.event_types import REQUEST_OPENED
from enc0re.matching.match import (
    REASONS,
    _identity,
    _titles,
    project_evidence,
    read_name,
    tolerance,
)
from enc0re.matching.parser import Evidence
from enc0re.matching.queue import BATCH, MAX_ATTEMPTS, retry_delay
from enc0re.models import CatalogTitle, ReleaseSource, TrackerRequest
from enc0re.outbox import iso, publish_event
from enc0re.releases import counts_sql
from enc0re.settings import MEDIA_TYPE_SCOPE, enabled_scopes
from enc0re.variants import Profile, current_profile

log = logging.getLogger("enc0re.matching")


# What a matched request says about its variant (`match_reason` on a matched request).
REASONS_MATCHED = {
    "variant": "Asks for one variant.",
    "whole_unit": "The name doesn't pick one variant; asks for the whole title or season.",
}


@dataclass
class RequestDecision:
    """`status` is `matched` or `unresolved`; the unit is set when matched."""

    status: str
    reason: str
    evidence: Evidence
    detail: str | None = None
    media_type: str | None = None
    tmdb_id: int | None = None
    season_number: int | None = None
    episode_number: int | None = None
    variant_key: str | None = None  # None = any variant of the title or season

    @property
    def message(self) -> str:
        text_ = REASONS.get(self.reason) or REASONS_MATCHED[self.reason]
        return f"{text_} {self.detail}" if self.detail else text_


def decide_request(
    db: Session, req: TrackerRequest, *, profile: Profile | None = None
) -> RequestDecision:
    profile = profile or current_profile(db)
    evidence = read_name(profile, req.name, req.evidence)

    def review(reason: str, detail: str | None = None) -> RequestDecision:
        return RequestDecision("unresolved", reason, evidence, detail)

    # 1. media identity
    given: dict[str, Any] | None = req.title_set
    if given:
        media_type, tmdb_id = given["media_type"], int(given["tmdb_id"])
    else:
        problem, media_type, tmdb_id = _identity(db, req.external_ids or {})
        if problem:
            return review(problem)
    if titles := _titles(db, media_type, tmdb_id):
        evidence = read_name(profile, req.name, req.evidence, titles)
    elif given:
        return review("unknown_title", "The title a manager set is not in the catalog.")

    # 2. scope
    episode = None
    if media_type == "movie":
        if evidence.scope not in (None, "movie"):
            return review("scope_conflict", f"A movie, but the name says {evidence.scope}.")
        season = None
    else:
        if given and given.get("season_number") is not None:
            season = int(given["season_number"])
            episode = evidence.episode if evidence.scope == "episode" else None
        else:
            if evidence.scope == "multi_season":
                return review("multi_season")
            if evidence.scope == "movie":
                return review("scope_conflict", "A series, but the source says movie.")
            if evidence.scope is None or evidence.season is None:
                return review("unknown_scope")
            season = evidence.season
            episode = evidence.episode if evidence.scope == "episode" else None
    if MEDIA_TYPE_SCOPE[media_type] not in enabled_scopes(db):
        return review("scope_disabled")

    # 3. variant: nothing known, or several fits, means the whole unit. The
    # profile's layers don't narrow a request: "DV HDR10" asks for either.
    outcome, keys, _missing = project_evidence(profile, evidence, layered=False)
    if outcome == "none":
        return review("variant_not_claimable", "The group doesn't encode this variant.")
    variant = keys[0] if outcome == "ok" else None
    return RequestDecision(
        "matched",
        "variant" if variant else "whole_unit",
        evidence,
        media_type=media_type,
        tmdb_id=tmdb_id,
        season_number=season,
        episode_number=episode,
        variant_key=variant,
    )


def process_request(db: Session, request_id: int) -> RequestDecision | None:
    """Match one pending request in the caller's transaction (row-locked, so
    two workers never take the same one); None when it isn't pending any more."""
    req = db.scalar(
        select(TrackerRequest)
        .where(
            TrackerRequest.id == request_id,
            TrackerRequest.match_status == "pending",
            TrackerRequest.withdrawn_at.is_(None),
        )
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if req is None:
        return None
    decision = decide_request(db, req)
    req.match_status = decision.status
    req.match_reason = decision.reason
    req.match_detail = decision.detail
    req.parsed = decision.evidence.to_json()
    req.media_type = decision.media_type
    req.tmdb_id = decision.tmdb_id
    req.season_number = decision.season_number
    req.episode_number = decision.episode_number
    req.variant_key = decision.variant_key
    req.matched_at = func.now()
    req.last_error = None
    db.flush()
    return decision


# ---------------------------------------------------------------- fulfilment

# A request is covered by a counting release on its unit (its variant, when it
# has one) published after the request, minus the matching tolerance. The mark
# is kept once set, cleared when that release stops counting or no longer fits
# the request's unit (a re-match), and set again by the next release.
CLEAR_FULFILMENT = text(
    f"""
    UPDATE tracker_request q
    SET fulfilled_release_id = NULL, fulfilled_at = NULL
    WHERE q.fulfilled_release_id IS NOT NULL
      AND NOT EXISTS (
        SELECT 1 FROM release r
        WHERE r.id = q.fulfilled_release_id
          AND {counts_sql("r")}
          AND r.media_type = q.media_type AND r.tmdb_id = q.tmdb_id
          AND r.season_number IS NOT DISTINCT FROM q.season_number
          AND (q.variant_key IS NULL OR r.variant_key = q.variant_key))
    """
)

SET_FULFILMENT = text(
    f"""
    UPDATE tracker_request q
    SET fulfilled_release_id = f.release_id, fulfilled_at = now()
    FROM (
        SELECT q2.id AS request_id, (
            SELECT r.id FROM release r
            WHERE r.media_type = q2.media_type AND r.tmdb_id = q2.tmdb_id
              AND r.season_number IS NOT DISTINCT FROM q2.season_number
              AND (q2.variant_key IS NULL OR r.variant_key = q2.variant_key)
              AND r.published_at >= q2.requested_at - make_interval(secs => :tolerance)
              AND {counts_sql("r")}
            ORDER BY r.published_at, r.id
            LIMIT 1) AS release_id
        FROM tracker_request q2
        WHERE q2.fulfilled_release_id IS NULL
          AND q2.match_status = 'matched'
          AND q2.withdrawn_at IS NULL
    ) f
    WHERE q.id = f.request_id AND f.release_id IS NOT NULL
    """
)


def refresh_fulfilment(db: Session) -> tuple[int, int]:
    """Clear marks whose release no longer fits, then set new ones.
    Returns (cleared, set). Idempotent; the worker runs it every iteration."""
    cleared = db.execute(CLEAR_FULFILMENT).rowcount
    seconds = tolerance(db).total_seconds()
    marked = db.execute(SET_FULFILMENT, {"tolerance": seconds}).rowcount
    return cleared, marked


# ---------------------------------------------------------------- queue


def _due_ids(limit: int) -> list[int]:
    with session_scope() as db:
        return list(
            db.scalars(
                select(TrackerRequest.id)
                .where(
                    TrackerRequest.match_status == "pending",
                    TrackerRequest.withdrawn_at.is_(None),
                    or_(
                        TrackerRequest.next_attempt_at.is_(None),
                        TrackerRequest.next_attempt_at <= func.now(),
                    ),
                )
                .order_by(TrackerRequest.id)
                .limit(limit)
            )
        )


def _record_failure(request_id: int, error: str) -> None:
    with session_scope() as db:
        r = db.get(TrackerRequest, request_id)
        if r is None or r.match_status != "pending":
            return
        r.attempts += 1
        r.last_error = error[:2000]
        if r.attempts >= MAX_ATTEMPTS:
            r.match_status = "unresolved"
            r.match_reason = "error"
            r.next_attempt_at = None
        else:
            r.next_attempt_at = func.now() + retry_delay(r.attempts)


def process_pending_requests(limit: int = BATCH) -> dict[str, int]:
    """Match due pending requests, oldest first; returns reason counts."""
    reasons: dict[str, int] = {}
    for rid in _due_ids(limit):
        try:
            with session_scope() as db:
                decision = process_request(db, rid)
        except Exception as exc:
            log.exception("matching request %s failed", rid)
            _record_failure(rid, f"{type(exc).__name__}: {exc}")
            reasons["failed"] = reasons.get("failed", 0) + 1
            continue
        if decision is not None:
            reasons[decision.reason] = reasons.get(decision.reason, 0) + 1
    return reasons


def requeue_requests(db: Session) -> int:
    """Match every live request again (after a profile, parser or group change).
    A manager's dismissal stays; so do `title_set` and fulfilment marks (the
    latter are checked against the new unit by `refresh_fulfilment`)."""
    return db.execute(
        update(TrackerRequest)
        .where(TrackerRequest.withdrawn_at.is_(None), TrackerRequest.match_status != "dismissed")
        .values(
            match_status="pending",
            match_reason=None,
            match_detail=None,
            attempts=0,
            next_attempt_at=None,
            last_error=None,
        )
    ).rowcount


# ---------------------------------------------------------------- announcing

# A request first seen open this long after it was asked for is not announced: the
# first sweep of a tracker with a long request list would otherwise flood chat.
# It is still marked, so it never announces later.
ANNOUNCE_MAX_AGE = timedelta(days=3)


def announce_opened(db: Session, *, limit: int = BATCH) -> tuple[int, int]:
    """Send `request.opened` for requests whose current opening wasn't announced
    yet, once they have been matched (so the event can name the title and variant).
    Returns (sent, skipped). Skipped: already filled, or older than ANNOUNCE_MAX_AGE.
    Idempotent: the mark is written in the same transaction as the event."""
    now = db.scalar(select(func.now()))
    rows = db.scalars(
        select(TrackerRequest)
        .where(
            TrackerRequest.status == "open",
            TrackerRequest.withdrawn_at.is_(None),
            TrackerRequest.match_status.in_(("matched", "unresolved")),
            TrackerRequest.opened_at.is_not(None),
            or_(
                TrackerRequest.opened_announced_at.is_(None),
                TrackerRequest.opened_announced_at < TrackerRequest.opened_at,
            ),
        )
        .order_by(TrackerRequest.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    ).all()
    profile = current_profile(db) if rows else None
    sent = skipped = 0
    for q in rows:
        q.opened_announced_at = now
        if q.fulfilled_release_id is not None or now - q.requested_at > ANNOUNCE_MAX_AGE:
            skipped += 1
            continue
        source = db.get(ReleaseSource, q.source_id)
        work = None
        if q.match_status == "matched":
            title = db.scalar(
                select(CatalogTitle.title).where(
                    CatalogTitle.media_type == q.media_type, CatalogTitle.tmdb_id == q.tmdb_id
                )
            )
            work = {
                "media_type": q.media_type,
                "tmdb_id": q.tmdb_id,
                "title": title,
                "season_number": q.season_number,
                "episode_number": q.episode_number,
                "variant_key": q.variant_key,
                "variant_label": profile.label_or_key(q.variant_key) if q.variant_key else None,
                "path": f"/title/{q.media_type}/{q.tmdb_id}",
            }
        publish_event(
            db,
            REQUEST_OPENED,
            request={
                "id": q.id,
                "source": {"name": source.name, "label": source.label},
                "name": q.name,
                "url": q.url,
                "requested_at": iso(q.requested_at),
                "claimed_on_tracker": q.claimed_on_tracker,
                "reward": (
                    {"amount": float(q.reward_amount), "unit": q.reward_unit}
                    if q.reward_amount is not None and q.reward_unit
                    else None
                ),
            },
            work=work,
        )
        sent += 1
    db.flush()
    return sent, skipped
