"""Manager view of core worker activity."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from enc0re import activity
from enc0re.models import WorkerStatus
from enc0re.web.deps import Admin, Db, Manager
from enc0re.worker.main import core_tasks
from enc0re.worker.status import HEARTBEAT_TIMEOUT, TaskResult

router = APIRouter(tags=["jobs"])


class CoreTaskOut(BaseModel):
    key: str
    label: str
    last_run: TaskResult | None
    requested_at: datetime | None


class WorkerStatusOut(BaseModel):
    online: bool
    heartbeat_at: datetime | None
    last_pass_at: datetime | None
    tasks: list[CoreTaskOut]


def worker_online(heartbeat: datetime | None, now: datetime) -> bool:
    return heartbeat is not None and now - heartbeat < HEARTBEAT_TIMEOUT


@router.get("/worker-status", response_model=WorkerStatusOut)
def worker_status(db: Db, _manager: Manager) -> WorkerStatusOut:
    status = db.get(WorkerStatus, 1)
    heartbeat = status.heartbeat_at if status else None
    results = status.tasks if status else {}
    requests = status.requests if status else {}
    return WorkerStatusOut(
        online=worker_online(heartbeat, datetime.now(UTC)),
        heartbeat_at=heartbeat,
        last_pass_at=status.last_pass_at if status else None,
        tasks=[
            CoreTaskOut(
                key=key, label=label, last_run=results.get(key), requested_at=requests.get(key)
            )
            for key, label, _ in core_tasks()
        ],
    )


@router.post("/worker-status/tasks/{key}", status_code=202)
def request_core_task(key: str, db: Db, admin: Admin) -> dict[str, datetime]:
    labels = {key: label for key, label, _ in core_tasks()}
    if key not in labels:
        raise HTTPException(404, "No such core worker task.")
    status = db.scalar(select(WorkerStatus).where(WorkerStatus.id == 1).with_for_update())
    now = datetime.now(UTC)
    if status is None or not worker_online(status.heartbeat_at, now):
        raise HTTPException(409, "Core worker is offline.")
    requested_at = status.requests.get(key)
    if requested_at is None:
        requested_at = now.isoformat()
        status.requests = {**status.requests, key: requested_at}
        activity.record(db, admin, "settings.core_task_requested", task=labels[key])
        db.commit()
    return {"requested_at": datetime.fromisoformat(requested_at)}
