"""Background worker.

Jobs: refresh the catalog projection when due or requested (milestone 1), and
expire claims past their deadline (milestone 2).
Milestone 3 adds release sources, matching, and event delivery to this loop.
Run several workers safely: each job takes a PostgreSQL advisory lock.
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


def run_once() -> None:
    try:
        expire_claims()
    except Exception:
        log.exception("claim expiry failed")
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
