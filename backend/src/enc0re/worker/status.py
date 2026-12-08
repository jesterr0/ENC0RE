"""Publish worker telemetry independently of the jobs' transactions."""

import logging
from datetime import UTC, datetime, timedelta
from threading import Event

from pydantic import BaseModel
from sqlalchemy import func, or_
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


def record_pass(tasks: dict[str, TaskResult]) -> None:
    try:
        with session_scope() as db:
            stmt = insert(WorkerStatus).values(
                id=1,
                last_pass_at=datetime.now(UTC),
                tasks={key: result.model_dump(mode="json") for key, result in tasks.items()},
            )
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=[WorkerStatus.id],
                    set_={"last_pass_at": stmt.excluded.last_pass_at, "tasks": stmt.excluded.tasks},
                    where=or_(
                        WorkerStatus.last_pass_at.is_(None),
                        WorkerStatus.last_pass_at < stmt.excluded.last_pass_at,
                    ),
                )
            )
    except SQLAlchemyError:
        log.exception("could not record core worker pass")
