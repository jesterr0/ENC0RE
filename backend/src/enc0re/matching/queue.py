"""The sighting queue: which sightings the worker (re)matches, and retries.

Each sighting is processed in its own transaction and locked FOR UPDATE SKIP
LOCKED (enc0re.matching.apply), so several workers can drain the queue at
once without an advisory lock: they simply skip each other's rows. A sighting
whose processing raises is retried with backoff; after MAX_ATTEMPTS it goes
to review with reason `error`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from enc0re.db import session_scope
from enc0re.matching.apply import process_sighting
from enc0re.models import ReleaseSource, Sighting

log = logging.getLogger("enc0re.matching")

MAX_ATTEMPTS = 5
BASE_DELAY = timedelta(seconds=30)
BATCH = 200


def requeue(
    db: Session, *, statuses: tuple[str, ...] = ("unresolved", "ignored", "matched")
) -> int:
    """Send sightings back to matching, e.g. after a parser fix (`enc0re reparse`).

    A sighting that completed a claim is never requeued; neither is a dismissed
    one unless "dismissed" is listed explicitly, nor a withdrawn one (its
    source sends it again to bring it back).
    """
    result = db.execute(
        update(Sighting)
        .where(
            Sighting.match_status.in_(statuses),
            Sighting.withdrawn_at.is_(None),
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
    # Requests read the same profile and parser: match them again too (cheap).
    from enc0re.matching.requests import requeue_requests

    requeue_requests(db)
    return result.rowcount


def retry_delay(attempts: int) -> timedelta:
    """30 s, 1 min, 2 min, ... after the 1st, 2nd, 3rd failure."""
    return BASE_DELAY * (2 ** max(attempts - 1, 0))


@dataclass
class QueueStats:
    processed: int = 0
    failed: int = 0
    reasons: dict[str, int] = field(default_factory=dict)


def _due_ids(limit: int, after: int, blocked_sources: set[int]) -> list[tuple[int, int]]:
    with session_scope() as db:
        return [
            (sighting_id, source_id)
            for sighting_id, source_id in db.execute(
                select(Sighting.id, Sighting.source_id)
                .where(
                    Sighting.id > after,
                    Sighting.source_id.not_in(blocked_sources),
                    Sighting.match_status == "pending",
                    Sighting.withdrawn_at.is_(None),
                    or_(Sighting.next_attempt_at.is_(None), Sighting.next_attempt_at <= func.now()),
                )
                .order_by(Sighting.id)
                .limit(limit)
            )
        ]


def caught_up() -> bool:
    """No sighting is due for matching (one waiting for a retry isn't due)."""
    return not _due_ids(1, 0, set())


def _record_failure(sighting_id: int, error: str) -> None:
    with session_scope() as db:
        s = db.get(Sighting, sighting_id)
        if s is None or s.match_status != "pending":
            return
        s.attempts += 1
        s.last_error = error[:2000]
        if s.attempts >= MAX_ATTEMPTS:
            s.match_status = "unresolved"
            s.match_reason = "error"
            s.next_attempt_at = None
        else:
            s.next_attempt_at = func.now() + retry_delay(s.attempts)


def process_pending(limit: int = BATCH) -> QueueStats:
    """Match due pending sightings, oldest first. Safe to run in several workers."""
    stats = QueueStats()
    blocked_sources: set[int] = set()
    after = 0
    remaining = limit
    while remaining > 0:
        due = _due_ids(remaining, after, blocked_sources)
        if not due:
            break
        for sid, source_id in due:
            after = sid
            if source_id in blocked_sources:
                continue
            try:
                with session_scope() as db:
                    # Take the source lock before the sighting, as adapter writes do.
                    source_locked = db.scalar(
                        select(ReleaseSource.id)
                        .where(ReleaseSource.id == source_id)
                        .with_for_update(read=True, skip_locked=True)
                    )
                    if source_locked is None:
                        # Backfill the batch from other sources.
                        blocked_sources.add(source_id)
                        continue
                    decision = process_sighting(db, sid)
            except Exception as exc:
                log.exception("matching sighting %s failed", sid)
                _record_failure(sid, f"{type(exc).__name__}: {exc}")
                stats.failed += 1
            else:
                if decision is not None:
                    stats.processed += 1
                    stats.reasons[decision.reason] = stats.reasons.get(decision.reason, 0) + 1
            remaining -= 1
    return stats
