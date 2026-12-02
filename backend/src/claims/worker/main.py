"""Background worker.

Jobs, in order on every iteration:
1. expire claims past their deadline (milestone 2),
2. match pending sightings (claims.matching.queue),
3. deliver completion events to consumers (claims.events),
4. refresh the catalog projection when due or requested (milestone 1).
Run several workers safely: catalog refresh takes an advisory lock; matching
and delivery lock individual rows with SKIP LOCKED.
"""

from __future__ import annotations

import logging
import signal
import threading
from datetime import UTC, datetime, timedelta

from claims.catalog.sync import CatalogNotConfigured, refresh_catalog
from claims.claiming import expire_due_claims
from claims.config import get_config
from claims.db import session_scope
from claims.events import deliver_due, ensure_consumers
from claims.matching.queue import process_pending
from claims.models import CatalogSyncState
from claims.settings import get_setting

log = logging.getLogger("claims.worker")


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


def match_sightings() -> None:
    stats = process_pending()
    if stats.processed or stats.failed:
        log.info(
            "matched %d sightings (%d failed): %s", stats.processed, stats.failed, stats.reasons
        )


def deliver_events() -> None:
    stats = deliver_due()
    if stats.delivered or stats.failed:
        log.info("delivered %d events, %d failed", stats.delivered, stats.failed)


def run_once() -> None:
    for job in (ensure_consumers, expire_claims, match_sightings, deliver_events):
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
        log.warning("CLAIMS_CATALOG_DATABASE_URL is not set; catalog refresh disabled")
    while not stop.is_set():
        try:
            run_once()
        except Exception:
            log.exception("worker iteration failed")
        stop.wait(cfg.worker_poll_seconds)
    log.info("worker stopped")
