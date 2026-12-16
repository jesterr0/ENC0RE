"""Run the core tasks on each pass, then refresh the catalog if due."""

from __future__ import annotations

import logging
import signal
import threading
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from time import monotonic

from enc0re import ops
from enc0re.catalog.sync import CatalogNotConfigured, catalog_next_run, refresh_catalog
from enc0re.claiming import expire_due_claims, remind_expiring_claims
from enc0re.config import get_config
from enc0re.db import session_scope
from enc0re.events import deliver_due, ensure_consumers
from enc0re.matching.queue import caught_up, process_pending
from enc0re.models import CatalogSyncState
from enc0re.worker.status import (
    TaskResult,
    heartbeat_loop,
    pending_requests,
    previous_results,
    record_results,
)

log = logging.getLogger("enc0re.worker")


def catalog_refresh_due(now: datetime | None = None) -> bool:
    """True when a manager asked for a refresh, or the interval has elapsed."""
    now = now or datetime.now(UTC)
    with session_scope() as db:
        state = db.get(CatalogSyncState, 1)
        return catalog_next_run(db, state, now) <= now


def expire_claims() -> int:
    """Expire overdue claims, then remind owners of claims about to expire."""
    with session_scope() as db:
        ids = expire_due_claims(db)
    if ids:
        log.info("expired %d claims: %s", len(ids), ids)
    with session_scope() as db:
        reminded = remind_expiring_claims(db)
    if reminded:
        log.info("sent expiry reminders for %d claims: %s", len(reminded), reminded)
    return len(ids)


def refresh_contribution() -> None:
    from enc0re.contribution import refresh_standings

    with session_scope() as db:
        changes = refresh_standings(db)
    if changes:
        log.info("contribution standings changed for %d members", len(changes))


def match_sightings() -> str | None:
    stats = process_pending()
    if stats.processed or stats.failed:
        log.info(
            "matched %d sightings (%d failed): %s", stats.processed, stats.failed, stats.reasons
        )
    # Alert staff once the queue is drained, so a burst (a profile change
    # re-matching thousands) is one summary, not one per batch.
    if caught_up():
        alerted = ops.send_review_alerts()
        if alerted:
            log.info("review alerts: %d sightings", alerted)
    return f"Failed to match {stats.failed} sightings." if stats.failed else None


def match_requests() -> str | None:
    from enc0re.matching.requests import (
        announce_opened,
        process_pending_requests,
        refresh_fulfilment,
    )

    reasons = process_pending_requests()
    if reasons:
        log.info("matched %d requests: %s", sum(reasons.values()), reasons)
    with session_scope() as db:
        cleared, marked = refresh_fulfilment(db)
    if cleared or marked:
        log.info("requests: %d fulfilled, %d reopened", marked, cleared)
    with session_scope() as db:
        sent, skipped = announce_opened(db)
    if sent or skipped:
        log.info("requests: %d announced, %d not announced", sent, skipped)
    failed = reasons.get("failed", 0)
    return f"Failed to match {failed} requests." if failed else None


def deliver_events() -> str | None:
    stats = deliver_due()
    if stats.delivered or stats.failed:
        log.info("delivered %d events, %d failed", stats.delivered, stats.failed)
    return f"Failed to deliver {stats.failed} events." if stats.failed else None


def prune_logs() -> None:
    from enc0re import logs

    with session_scope() as db:
        removed = logs.prune(db)
    if removed:
        log.info("removed %d old log entries", removed)


def core_tasks() -> tuple[tuple[str, str, Callable[[], object]], ...]:
    """Tasks in execution order, with the labels shown in Settings."""
    return (
        ("consumers", "Sync event consumers", ensure_consumers),
        ("claim-expiry", "Expire claims and send reminders", expire_claims),
        ("release-matching", "Match release sightings", match_sightings),
        ("request-matching", "Match and update tracker requests", match_requests),
        ("event-delivery", "Deliver events", deliver_events),
        ("contribution", "Refresh contribution standings", refresh_contribution),
        ("points-report", "Send the weekly points report", ops.send_points_report),
        ("log-retention", "Remove old log entries", prune_logs),
    )


def run_task(job: Callable[[], object], tracebacks: dict[str, str] | None = None) -> TaskResult:
    try:
        result = job()
        error = result if isinstance(result, str) else None
    except Exception as exc:
        log.exception("%s failed", job.__name__)
        if tracebacks is not None:
            tracebacks[job.__name__] = traceback.format_exc()
        error = f"{type(exc).__name__}. See the worker log for details."
    return TaskResult(finished_at=datetime.now(UTC), error=error)


def run_requested_tasks(stop: threading.Event) -> None:
    requests = pending_requests()
    if not requests:
        return
    for key, _, job in core_tasks():
        if stop.is_set():
            break
        if key in requests:
            record_results({key: run_task(job)}, requests)


def run_once() -> None:
    requests = pending_requests()
    tasks = core_tasks()
    tracebacks: dict[str, str] = {}
    previous = previous_results()
    results = {key: run_task(job, tracebacks) for key, _, job in tasks}
    try:
        ops.report_task_errors(
            results,
            {key: label for key, label, _ in tasks},
            previous,
            {key: tracebacks.get(job.__name__, "") for key, _, job in tasks},
        )
    except Exception:
        log.exception("could not report worker errors")
    record_results(results, requests, core_pass=True)
    if not get_config().catalog_database_url:
        return
    if not catalog_refresh_due():
        return
    try:
        stats = refresh_catalog()
        if stats:
            log.info("catalog refreshed: %s", stats)
    except CatalogNotConfigured:
        pass
    except Exception:
        log.exception("catalog refresh failed; previous catalog kept")


def run_forever() -> None:
    cfg = get_config()
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    log.info("worker started (poll every %ss)", cfg.worker_poll_seconds)
    if not cfg.catalog_database_url:
        log.warning("ENC0RE_CATALOG_DATABASE_URL is not set; catalog refresh disabled")
    threading.Thread(
        target=heartbeat_loop, args=(stop,), name="worker-heartbeat", daemon=True
    ).start()
    while not stop.is_set():
        try:
            run_once()
        except Exception:
            log.exception("worker iteration failed")
        next_pass = monotonic() + cfg.worker_poll_seconds
        while (remaining := next_pass - monotonic()) > 0 and not stop.wait(min(1, remaining)):
            if monotonic() >= next_pass:
                break
            try:
                run_requested_tasks(stop)
            except Exception:
                log.exception("could not process core worker requests")
    log.info("worker stopped")
