"""Manager view of core worker activity."""

from datetime import UTC, datetime

from fastapi import APIRouter
from pydantic import BaseModel

from enc0re.models import WorkerStatus
from enc0re.web.deps import Db, Manager
from enc0re.worker.main import core_tasks
from enc0re.worker.status import HEARTBEAT_TIMEOUT, TaskResult

router = APIRouter(tags=["jobs"])


class CoreTaskOut(BaseModel):
    key: str
    label: str
    last_run: TaskResult | None


class WorkerStatusOut(BaseModel):
    online: bool
    heartbeat_at: datetime | None
    last_pass_at: datetime | None
    tasks: list[CoreTaskOut]


@router.get("/worker-status", response_model=WorkerStatusOut)
def worker_status(db: Db, _manager: Manager) -> WorkerStatusOut:
    status = db.get(WorkerStatus, 1)
    heartbeat = status.heartbeat_at if status else None
    results = status.tasks if status else {}
    return WorkerStatusOut(
        online=heartbeat is not None and datetime.now(UTC) - heartbeat < HEARTBEAT_TIMEOUT,
        heartbeat_at=heartbeat,
        last_pass_at=status.last_pass_at if status else None,
        tasks=[
            CoreTaskOut(key=key, label=label, last_run=results.get(key))
            for key, label, _ in core_tasks()
        ],
    )
