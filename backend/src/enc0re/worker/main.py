"""Background worker.

Jobs, in order on every iteration:
1. expire claims past their deadline (milestone 2),
2. match pending sightings (enc0re.matching.queue),
3. match pending requests and mark the ones a release covers
   (enc0re.matching.requests),
4. deliver completion events to consumers (enc0re.events),
5. refresh the catalog projection when due or requested (milestone 1).
Run several workers safely: catalog refresh takes an advisory lock; matching
and delivery lock individual rows with SKIP LOCKED.
"""

from __future__ import annotations

import logging
import signal
import threading
from datetime import UTC, datetime, timedelta

from enc0re.catalog.sync import CatalogNotConfigured, refresh_catalog
from enc0re.claiming import expire_due_claims
from enc0re.config import get_config
from enc0re.db import session_scope
from enc0re.events import deliver_due, ensure_consumers
from enc0re.matching.queue import process_pending
from enc0re.models import CatalogSyncState
from enc0re.settings import get_setting

log = logging.getLogger("enc0re.worker")


def catalog_refresh_due(now: datetime | None = None) -> bool:
    """True when a manager asked for a refresh, or the interval has elapsed."""
    now = now or datetime.now(UTC)
    with session_scope() as db:
        state = db.get(CatalogSyncState, 1)
        hours = float(get_setting(db, "catalog.refresh_interval_hours"))
        if state.requested_at is not None:
            return True
        last_attempt = max(
            (t for t in (state.last_success_at, state.last_error_at) if t), default=None
        )
        if last_attempt is None:
            return True
        # After a failure, retry sooner than the normal interval.
        if state.last_error_at and state.last_error_at == last_attempt:
            return now - last_attempt >= timedelta(minutes=min(30, hours * 60))
        return now - last_attempt >= timedelta(hours=hours)


def expire_claims() -> int:
    with session_scope() as db:
        ids = expire_due_claims(db)
    if ids:
        log.info("expired %d claims: %s", len(ids), ids)
    return len(ids)


def refresh_contribution() -> None:
    from enc0re.contribution import refresh_standings

    with session_scope() as db:
        changes = refresh_standings(db)
    if changes:
        log.info("contribution standings changed for %d members", len(changes))


def match_sightings() -> None:
    stats = process_pending()
    if stats.processed or stats.failed:
        log.info(
            "matched %d sightings (%d failed): %s", stats.processed, stats.failed, stats.reasons
        )


def match_requests() -> None:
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


def deliver_events() -> None:
    stats = deliver_due()
    if stats.delivered or stats.failed:
        log.info("delivered %d events, %d failed", stats.delivered, stats.failed)


def run_once() -> None:
    for job in (
        ensure_consumers,
        expire_claims,
        match_sightings,
        match_requests,
        deliver_events,
        refresh_contribution,
    ):
        try:
            job()
        except Exception:
            log.exception("%s failed", job.__name__)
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
    while not stop.is_set():
        try:
            run_once()
        except Exception:
            log.exception("worker iteration failed")
        stop.wait(cfg.worker_poll_seconds)
    log.info("worker stopped")
