"""Keep warnings and errors in the database so staff can read them (Settings → Logs).

`DbLogHandler` sits on the logging tree of the long-running commands (`web`,
`worker`). It must never slow down, break or recurse into the code that logs:
`emit()` only queues a record, and a daemon thread writes batches. When the
database is down the batch is dropped and one line goes to stderr. Standard
output is unchanged; this is in addition to it.

Secrets are removed by `redact()` before anything is stored. That is best
effort, so the viewer is admin-only and entries are short-lived.
"""

from __future__ import annotations

import atexit
import logging
import queue
import re
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from enc0re.models import LogEntry
from enc0re.settings import get_setting

MESSAGE_LIMIT = 4_000
TRACEBACK_LIMIT = 16_000
COLLAPSE_SECONDS = 60
QUEUE_SIZE = 1_000
BATCH_SIZE = 100
FLUSH_SECONDS = 2.0
ERROR_REPORT_SECONDS = 60.0
# Never recorded: the database layer (a failing insert would log another failure)
# and this module.
IGNORED_ROOTS = ("sqlalchemy",)
IGNORED_LOGGERS = ("enc0re.logs",)

_REDACTED = "[redacted]"
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), replacement)
    for pattern, replacement in (
        # Source tokens (cs_...) and personal API tokens (pt_...).
        (r"\b(cs|pt)_[A-Za-z0-9_-]{16,}", rf"\1_{_REDACTED}"),
        # Headers and cookies, to the end of the line.
        (
            r"\b(authorization|proxy-authorization|cookie|set-cookie)(\s*[:=]\s*)[^\r\n]+",
            rf"\1\2{_REDACTED}",
        ),
        (r"\bbearer\s+[A-Za-z0-9._~+/=-]{8,}", f"Bearer {_REDACTED}"),
        # user:password@ in a URL.
        (r"(\b[a-z][a-z0-9+.-]*://)[^/\s:@]+:[^/\s@]+@", rf"\1{_REDACTED}@"),
        # Webhook URLs carry their secret in the path.
        (
            r"((?:hooks\.slack\.com/services|discord(?:app)?\.com/api/webhooks)/)\S+",
            rf"\1{_REDACTED}",
        ),
        # Secrets in a query string.
        (
            r"([?&](?:token|key|secret|password|api_key|apikey|access_token|sig|signature)=)[^&\s\"']+",
            rf"\1{_REDACTED}",
        ),
        # password=..., "token": "...", secret: ...
        (
            r"\b(password|passwd|secret|token|api[_-]?key|csrf[_-]?token)(\"?'?\s*[:=]\s*\"?'?)[^\s,;\"'&})]+",
            rf"\1\2{_REDACTED}",
        ),
        # Invite, reset and access links hold a bearer credential in the path.
        (r"(/(?:reset|join|invite|invites|accept|links)/)[A-Za-z0-9_-]{16,}", rf"\1{_REDACTED}"),
    )
)


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass(frozen=True)
class Entry:
    at: datetime
    level: int
    component: str
    logger: str
    message: str
    traceback: str | None = None
    source_id: int | None = None

    @property
    def key(self) -> tuple[str, str, int, str]:
        """What makes two entries "the same": numbers (ids, counts) are ignored."""
        return (self.component, self.logger, self.level, _normal(self.message))


def make_entry(
    *,
    at: datetime,
    level: int,
    component: str,
    logger: str,
    message: str,
    traceback: str | None = None,
    source_id: int | None = None,
) -> Entry:
    """Redact and truncate, the same for core records and ingested ones."""
    return Entry(
        at=at,
        level=level,
        component=component[:64],
        logger=logger[:128],
        message=_clip(redact(message), MESSAGE_LIMIT),
        traceback=_clip(redact(traceback), TRACEBACK_LIMIT) if traceback else None,
        source_id=source_id,
    )


def _normal(message: str) -> str:
    return re.sub(r"\d+", "", message)


class Collapser:
    """Folds an identical entry seen again within a minute into its first row.

    With `from_db`, the earlier row is looked up in the table (for a short-lived
    collapser, as in a request); otherwise this object remembers the rows it wrote.
    """

    def __init__(self, from_db: bool = False) -> None:
        self._recent: dict[tuple, tuple[int, datetime]] = {}
        self._from_db = from_db

    def _find(self, db: Session, entry: Entry) -> tuple[int, datetime] | None:
        known = self._recent.get(entry.key)
        if known is not None or not self._from_db:
            return known
        cutoff = entry.at - timedelta(seconds=COLLAPSE_SECONDS)
        rows = db.execute(
            select(LogEntry.id, LogEntry.last_at, LogEntry.message)
            .where(
                LogEntry.component == entry.component,
                LogEntry.logger == entry.logger,
                LogEntry.level == entry.level,
                LogEntry.last_at >= cutoff,
            )
            .order_by(LogEntry.id.desc())
            .limit(50)
        )
        for row in rows:
            if _normal(row.message) == entry.key[3]:
                return row.id, row.last_at
        return None

    def write(self, db: Session, entries: Iterable[Entry]) -> None:
        for entry in entries:
            known = self._find(db, entry)
            if known and abs((entry.at - known[1]).total_seconds()) <= COLLAPSE_SECONDS:
                updated = db.execute(
                    update(LogEntry)
                    .where(LogEntry.id == known[0])
                    .values(
                        repeat_count=LogEntry.repeat_count + 1,
                        last_at=func.greatest(LogEntry.last_at, entry.at),
                    )
                ).rowcount
                if updated:
                    self._recent[entry.key] = (known[0], max(entry.at, known[1]))
                    continue
            row = LogEntry(
                at=entry.at,
                last_at=entry.at,
                level=entry.level,
                component=entry.component,
                source_id=entry.source_id,
                logger=entry.logger,
                message=entry.message,
                traceback=entry.traceback,
            )
            db.add(row)
            db.flush()
            self._recent[entry.key] = (row.id, entry.at)
        if len(self._recent) > 500:
            cutoff = max((at for _, at in self._recent.values()), default=None)
            if cutoff:
                self._recent = {
                    key: value
                    for key, value in self._recent.items()
                    if (cutoff - value[1]).total_seconds() <= COLLAPSE_SECONDS
                }


class DbLogHandler(logging.Handler):
    """Queue records; a background thread stores them in batches."""

    def __init__(self, component: str, level: int = logging.WARNING) -> None:
        super().__init__(level)
        self.component = component
        self._queue: queue.Queue[Entry] = queue.Queue(QUEUE_SIZE)
        self._collapser = Collapser()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_report = 0.0

    # Producer side: never blocks, never raises.
    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.name.split(".")[0] in IGNORED_ROOTS or record.name in IGNORED_LOGGERS:
                return
            if threading.current_thread() is self._thread:
                return
            trace = None
            if record.exc_info and record.exc_info[0] is not None:
                trace = logging.Formatter().formatException(record.exc_info)
            entry = make_entry(
                at=datetime.fromtimestamp(record.created, UTC),
                level=record.levelno,
                component=self.component,
                logger=record.name,
                message=record.getMessage(),
                traceback=trace,
            )
            try:
                self._queue.put_nowait(entry)
            except queue.Full:
                try:
                    self._queue.get_nowait()  # drop the oldest
                    self._queue.put_nowait(entry)
                except (queue.Empty, queue.Full):
                    pass
        except Exception:
            pass

    # Consumer side.
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="enc0re-log-writer", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.flush_now(wait=FLUSH_SECONDS)

    def flush_now(self, wait: float = 0.0) -> int:
        """Store what is queued (up to one batch). Returns how many entries were taken."""
        batch: list[Entry] = []
        try:
            batch.append(self._queue.get(timeout=wait) if wait else self._queue.get_nowait())
            while len(batch) < BATCH_SIZE:
                batch.append(self._queue.get_nowait())
        except queue.Empty:
            pass
        if batch:
            self._store(batch)
        return len(batch)

    def _store(self, batch: list[Entry]) -> None:
        from enc0re.db import session_scope

        try:
            with session_scope() as db:
                self._collapser.write(db, batch)
        except Exception as exc:
            # The collapser may now point at rows that were rolled back.
            self._collapser = Collapser()
            now = time.monotonic()
            if now - self._last_report >= ERROR_REPORT_SECONDS:
                self._last_report = now
                print(
                    f"enc0re.logs: dropped {len(batch)} log entries ({type(exc).__name__})",
                    file=sys.stderr,
                )

    def close(self) -> None:
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=FLUSH_SECONDS + 1)
        while self.flush_now():
            pass
        super().close()


_installed: DbLogHandler | None = None


def install(component: str, level: int = logging.WARNING) -> DbLogHandler:
    """Record warnings and errors of this process, from the root logger and uvicorn's.

    uvicorn's own logger does not propagate to the root one, so it is attached
    separately: that is where an unhandled exception in a route is logged.
    """
    global _installed
    if _installed is not None:
        return _installed
    handler = DbLogHandler(component, level)
    handler.start()
    logging.getLogger().addHandler(handler)
    logging.getLogger("uvicorn").addHandler(handler)
    _installed = handler
    atexit.register(uninstall)  # store what is still queued when the process ends
    return handler


def uninstall() -> None:
    global _installed
    handler, _installed = _installed, None
    if handler is not None:
        logging.getLogger().removeHandler(handler)
        logging.getLogger("uvicorn").removeHandler(handler)
        handler.close()


def prune(db: Session, now: datetime | None = None) -> int:
    """Delete entries past the retention days, then the oldest beyond the row limit."""
    now = now or datetime.now(UTC)
    days = int(get_setting(db, "logs.retention_days"))
    limit = int(get_setting(db, "logs.max_rows"))
    removed = db.execute(
        delete(LogEntry).where(LogEntry.last_at < now - timedelta(days=days))
    ).rowcount
    total = db.scalar(select(func.count()).select_from(LogEntry)) or 0
    if total > limit:
        cutoff = db.scalar(select(LogEntry.id).order_by(LogEntry.id.desc()).offset(limit).limit(1))
        if cutoff is not None:
            removed += db.execute(delete(LogEntry).where(LogEntry.id <= cutoff)).rowcount
    return removed


# --- Entries reported by extensions (docs/reference/contracts/release-source.md, "Log reports") ---

MAX_INGEST_ENTRIES = 100
MAX_INGEST_BYTES = 256 * 1024
INGEST_PER_HOUR = 600
INGEST_LEVELS = {"warning": logging.WARNING, "error": logging.ERROR, "critical": logging.CRITICAL}
_RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class LogsError(ValueError):
    """A log report the contract refuses."""


def _parse(body: object) -> list[Entry | tuple]:
    if not isinstance(body, dict) or not isinstance(body.get("entries"), list):
        raise LogsError("The body must be a JSON object with an 'entries' list.")
    raw = body["entries"]
    if not 1 <= len(raw) <= MAX_INGEST_ENTRIES:
        raise LogsError(f"'entries' must hold 1 to {MAX_INGEST_ENTRIES} entries.")
    out = []
    for index, item in enumerate(raw):
        where = f"entries[{index}]"
        if not isinstance(item, dict):
            raise LogsError(f"{where} must be an object.")
        level = item.get("level")
        if not isinstance(level, str) or level.lower() not in INGEST_LEVELS:
            raise LogsError(f"{where}.level must be one of {', '.join(INGEST_LEVELS)}.")
        at = item.get("at")
        if not isinstance(at, str) or not _RFC3339.match(at):
            raise LogsError(f"{where}.at must be an RFC 3339 time with an offset.")
        when = datetime.fromisoformat(at.replace("Z", "+00:00"))
        logger_name, message, trace = item.get("logger"), item.get("message"), item.get("traceback")
        if not isinstance(logger_name, str) or not 1 <= len(logger_name) <= 128:
            raise LogsError(f"{where}.logger must be a string of 1 to 128 characters.")
        if not isinstance(message, str) or not message:
            raise LogsError(f"{where}.message must be a non-empty string.")
        if trace is not None and not isinstance(trace, str):
            raise LogsError(f"{where}.traceback must be a string.")
        out.append((when, INGEST_LEVELS[level.lower()], logger_name, message, trace))
    return out


def record_ingested(
    db: Session, source, body: object, now: datetime | None = None
) -> tuple[int, int]:
    """Store an extension's entries; returns (stored, dropped by the hourly limit).

    The caller holds the source's write lock, so the count below is not racy.
    """
    parsed = _parse(body)
    now = now or datetime.now(UTC)
    used = (
        db.scalar(
            select(func.coalesce(func.sum(LogEntry.repeat_count), 0)).where(
                LogEntry.source_id == source.id,
                LogEntry.last_at >= now - timedelta(hours=1),
                LogEntry.logger != DROP_LOGGER,
            )
        )
        or 0
    )
    room = max(0, INGEST_PER_HOUR - int(used))
    kept, dropped = parsed[:room], len(parsed) - min(room, len(parsed))
    entries = [
        make_entry(
            # A source's clock is not trusted: nothing from the future.
            at=min(when, now),
            level=level,
            component=source.name,
            logger=name,
            message=message,
            traceback=trace,
            source_id=source.id,
        )
        for when, level, name, message, trace in kept
    ]
    if dropped:
        entries.append(
            make_entry(
                at=now,
                level=logging.WARNING,
                component=source.name,
                logger=DROP_LOGGER,
                message=f"{dropped} log entries dropped: more than {INGEST_PER_HOUR} per hour",
                source_id=source.id,
            )
        )
    Collapser(from_db=True).write(db, entries)
    return len(kept), dropped


DROP_LOGGER = "enc0re.ingest"
