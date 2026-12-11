"""Publish worker telemetry independently of the jobs' transactions."""

import logging
from datetime import UTC, datetime, timedelta
from threading import Event

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from enc0re.db import session_scope
from enc0re.models import WorkerStatus

log = logging.getLogger("enc0re.worker")
HEARTBEAT_INTERVAL = 15
HEARTBEAT_TIMEOUT = timedelta(minutes=1)


class TaskResult(BaseModel):
    finished_at: datetime
    error: str | None = None


def report_heartbeat() -> None:
    with session_scope() as db:
        stmt = insert(WorkerStatus).values(id=1, heartbeat_at=func.now())
        db.execute(
            stmt.on_conflict_do_update(
                index_elements=[WorkerStatus.id],
                set_={
                    "heartbeat_at": func.greatest(
                        WorkerStatus.heartbeat_at, stmt.excluded.heartbeat_at
                    )
                },
            )
        )


def heartbeat_loop(stop: Event) -> None:
    # Keep reporting even while a catalog refresh or consumer takes a long time.
    while not stop.is_set():
        try:
            report_heartbeat()
        except SQLAlchemyError:
            log.exception("could not record worker heartbeat")
        stop.wait(HEARTBEAT_INTERVAL)


def pending_requests() -> dict[str, str]:
    with session_scope() as db:
        return db.scalar(select(WorkerStatus.requests).where(WorkerStatus.id == 1)) or {}


def previous_results() -> dict[str, dict]:
    with session_scope() as db:
        return db.scalar(select(WorkerStatus.tasks).where(WorkerStatus.id == 1)) or {}


def record_results(
    tasks: dict[str, TaskResult], requests: dict[str, str], *, core_pass: bool = False
) -> None:
    finished_at = datetime.now(UTC)
    try:
        with session_scope() as db:
            db.execute(insert(WorkerStatus).values(id=1).on_conflict_do_nothing())
            status = db.get_one(WorkerStatus, 1, with_for_update=True)
            results = status.tasks.copy()
            pending = status.requests.copy()
            for key, result in tasks.items():
                previous = results.get(key)
                if (
                    previous is None
                    or TaskResult.model_validate(previous).finished_at < result.finished_at
                ):
                    results[key] = result.model_dump(mode="json")
                if key in requests and pending.get(key) == requests[key]:
                    del pending[key]
            status.tasks = results
            status.requests = pending
            if core_pass and (status.last_pass_at is None or status.last_pass_at < finished_at):
                status.last_pass_at = finished_at
    except SQLAlchemyError:
        log.exception("could not record core worker results")
