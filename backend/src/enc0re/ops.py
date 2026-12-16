"""Operator events (docs/reference/contracts/completion-event.md, 1.1) and extension status.

Operator events are for the group's staff: a worker task that failed, a sighting
that needs a person, the weekly points report. They go through the same outbox
as claim events, to consumers that name them, so a group can send them to a
staff chat room, a mailbox or a ticket queue. Nothing here is shown to members.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.contribution import enabled as contribution_enabled
from enc0re.contribution import summaries
from enc0re.db import session_scope
from enc0re.event_types import (
    OPS_CLAIM_REVIEW,
    OPS_ERROR,
    OPS_POINTS_REPORT,
    OPS_REVIEW_SUMMARY,
)
from enc0re.models import Claim, ConsumerSubscription, ExtensionStatus, ReleaseSource, Sighting
from enc0re.outbox import claim_section, iso, publish_event
from enc0re.settings import get_setting, set_setting

log = logging.getLogger("enc0re.ops")

MAX_TRACEBACK = 4000
MAX_DETAIL = 500
STATES = ("ok", "degraded", "down")
DEFAULT_TTL = 300
MAX_TTL = 86400


def has_subscriber(db: Session, event_type: str) -> bool:
    """True when an enabled consumer names `event_type`; nobody else needs the event."""
    return (
        db.scalar(
            select(ConsumerSubscription.consumer).where(
                ConsumerSubscription.event_type == event_type
            )
        )
        is not None
    )


# ------------------------------------------------------------------ errors


def report_task_errors(
    results: dict[str, Any],
    labels: dict[str, str],
    previous: dict[str, Any],
    tracebacks: dict[str, str],
) -> None:
    """One `ops.error` for each worker task that started failing this pass.

    A task that keeps failing is reported once, when it starts; it is reported
    again after it has succeeded in between.
    """
    failed = {
        key: result
        for key, result in results.items()
        if result.error and not (previous.get(key) or {}).get("error")
    }
    if not failed:
        return
    with session_scope() as db:
        if not has_subscriber(db, OPS_ERROR):
            return
        for key, result in failed.items():
            publish_event(
                db,
                OPS_ERROR,
                error={
                    "origin": "worker",
                    "task": key,
                    "label": labels.get(key, key),
                    "message": result.error,
                    "traceback": tracebacks.get(key, "")[-MAX_TRACEBACK:] or None,
                },
            )


# ------------------------------------------------------------------ review


# Up to this many new review items in one go are sent one by one; more become
# one ops.review_summary (a profile change or a backfill can send thousands).
REVIEW_ALERT_LIMIT = 5


def _pending_alerts(db: Session):
    """Sightings in review whose reason staff haven't been alerted about.

    A review-mode source sends everything to review by design (`untrusted_source`);
    that is its queue, not news. A withdrawn item is no longer waiting.
    """
    return db.scalars(
        select(Sighting)
        .where(
            Sighting.match_status == "unresolved",
            Sighting.match_reason != "untrusted_source",
            Sighting.withdrawn_at.is_(None),
            Sighting.review_alerted_reason.is_distinct_from(Sighting.match_reason),
        )
        .order_by(Sighting.id)
        .with_for_update(skip_locked=True)
    ).all()


def _review_event(db: Session, sighting: Sighting, source: ReleaseSource) -> None:
    claim = db.get(Claim, sighting.claim_id) if sighting.claim_id else None
    sections: dict[str, Any] = {
        "review": {"reason": sighting.match_reason, "detail": sighting.match_detail},
        "sighting": {
            "id": sighting.id,
            "source": source.name,
            "source_label": source.label,
            "name": sighting.raw_name,
        },
    }
    if claim is not None:
        sections["claim"] = claim_section(db, claim)
    publish_event(db, OPS_CLAIM_REVIEW, claim_id=claim.id if claim else None, **sections)


def _counts(values) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


def send_review_alerts() -> int:
    """Tell staff about sightings that newly wait in review. Returns how many.

    Each sighting is reported once per reason: a re-match that leaves it in
    review for the same reason (a profile save, `enc0re reparse`) is quiet. Up
    to REVIEW_ALERT_LIMIT go out as one `ops.claim_review` each; more go out as
    one `ops.review_summary`, so a burst is one message. They are marked as
    reported even when no consumer names the event, so turning one on later
    doesn't replay the queue.
    """
    with session_scope() as db:
        rows = _pending_alerts(db)
        if not rows:
            return 0
        sources = {s.id: s for s in db.scalars(select(ReleaseSource))}
        if len(rows) <= REVIEW_ALERT_LIMIT:
            if has_subscriber(db, OPS_CLAIM_REVIEW):
                for s in rows:
                    _review_event(db, s, sources[s.source_id])
        elif has_subscriber(db, OPS_REVIEW_SUMMARY):
            publish_event(
                db,
                OPS_REVIEW_SUMMARY,
                summary={
                    "new": len(rows),
                    "in_review": db.scalar(
                        select(func.count())
                        .select_from(Sighting)
                        .where(Sighting.match_status == "unresolved")
                    ),
                    "reasons": _counts(s.match_reason for s in rows),
                    "sources": _counts(sources[s.source_id].name for s in rows),
                    "examples": [
                        {"id": s.id, "name": s.raw_name, "reason": s.match_reason}
                        for s in rows[:REVIEW_ALERT_LIMIT]
                    ],
                },
            )
        for s in rows:
            s.review_alerted_reason = s.match_reason
        return len(rows)


# ------------------------------------------------------------------ points

# Monday is 0, as in datetime.weekday().
DEFAULT_REPORT: dict[str, Any] | None = None


def _last_slot(now: datetime, weekday: int, hour: int) -> datetime:
    slot = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    slot -= timedelta(days=(slot.weekday() - weekday) % 7)
    return slot - timedelta(days=7) if slot > now else slot


def report_config(db: Session) -> dict[str, int] | None:
    raw = get_setting(db, "ops.points_report")
    if not isinstance(raw, dict):
        return None
    weekday, hour = raw.get("weekday"), raw.get("hour")
    if isinstance(weekday, int) and isinstance(hour, int) and 0 <= weekday <= 6 and 0 <= hour <= 23:
        return {"weekday": weekday, "hour": hour}
    return None


def points_report_payload(db: Session, now: datetime) -> dict[str, Any]:
    members = summaries(db, now=now)
    counts: dict[str, int] = {}
    for m in members:
        counts[m.status] = counts.get(m.status, 0) + 1
    return {
        "generated_at": iso(now),
        "window_days": get_setting(db, "contribution.window_days"),
        "minimum": get_setting(db, "contribution.minimum"),
        "counts": counts,
        "members": [
            {
                "member": m.username,
                "status": m.status,
                "active": m.active,
                "all_time": m.all_time,
                "falling": m.falling,
                "minimum": m.minimum,
                "exempt": m.exempt,
                "last_completion": iso(m.last_completion),
                "needs_value": m.needs_value,
            }
            for m in members
        ],
    }


def send_points_report(now: datetime | None = None) -> str | None:
    """Publish the weekly `ops.points_report` once its slot has passed.

    Enabling the report does not send one for a slot already gone: the first
    check only starts the clock.
    """
    now = now or datetime.now(UTC)
    with session_scope() as db:
        config = report_config(db)
        if config is None or not contribution_enabled(db):
            return None
        last = get_setting(db, "ops.points_report_last")
        slot = _last_slot(now, config["weekday"], config["hour"])
        if last is None:
            set_setting(db, "ops.points_report_last", iso(now))
            return None
        if datetime.fromisoformat(last) >= slot:
            return None
        if has_subscriber(db, OPS_POINTS_REPORT):
            publish_event(db, OPS_POINTS_REPORT, report=points_report_payload(db, now))
        set_setting(db, "ops.points_report_last", iso(now))
    return None


# ------------------------------------------------------------------ status


class StatusError(ValueError):
    pass


def record_status(db: Session, source: ReleaseSource, body: object) -> ExtensionStatus:
    if not isinstance(body, dict):
        raise StatusError("The body must be a JSON object.")
    key, label, state = body.get("key"), body.get("label"), body.get("state")
    if not isinstance(key, str) or not (1 <= len(key) <= 64) or not key.isascii():
        raise StatusError("'key' must be a string of 1 to 64 ASCII characters.")
    if not isinstance(label, str) or not (1 <= len(label.strip()) <= 80):
        raise StatusError("'label' must be a string of 1 to 80 characters.")
    if state not in STATES:
        raise StatusError(f"'state' must be one of {', '.join(STATES)}.")
    detail = body.get("detail")
    if detail is not None and not isinstance(detail, str):
        raise StatusError("'detail' must be a string.")
    ttl = body.get("ttl_seconds", DEFAULT_TTL)
    if isinstance(ttl, bool) or not isinstance(ttl, int) or not (30 <= ttl <= MAX_TTL):
        raise StatusError(f"'ttl_seconds' must be a whole number from 30 to {MAX_TTL}.")
    row = db.scalar(
        select(ExtensionStatus)
        .where(ExtensionStatus.source_id == source.id, ExtensionStatus.key == key)
        .with_for_update()
    )
    if row is None:
        row = ExtensionStatus(source_id=source.id, key=key)
        db.add(row)
    row.label = label.strip()
    row.state = state
    row.detail = detail[:MAX_DETAIL] if detail else None
    row.ttl_seconds = ttl
    row.reported_at = datetime.now(UTC)
    db.flush()
    return row


def effective_state(row: ExtensionStatus, now: datetime) -> tuple[str, bool]:
    """(state, stale): a report older than its TTL no longer says the thing is up."""
    if now - row.reported_at > timedelta(seconds=row.ttl_seconds):
        return "down", True
    return row.state, False
