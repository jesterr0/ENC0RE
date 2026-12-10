"""Manager controls and source-scoped job telemetry."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import select

from enc0re import activity
from enc0re.models import ReleaseSource
from enc0re.web.deps import Admin, Db, Manager
from enc0re.web.routes.ingest import Source, lock_source_for_write

router = APIRouter()
adapter_router = APIRouter(prefix="/api/ingest/v1")
JobKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]


class JobReport(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    next_at: AwareDatetime | None = None
    run_id: UUID | None = None
    request_id: UUID | None = None
    started_at: AwareDatetime | None = None
    finished_at: AwareDatetime | None = None
    result: Literal["running", "succeeded", "failed"] | None = None
    duration: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    error: str | None = Field(default=None, max_length=160)


class Heartbeat(BaseModel):
    instance: UUID
    jobs: dict[JobKey, JobReport] = Field(max_length=32)


def online(state, now):
    heartbeat = state.get("heartbeat")
    return bool(heartbeat and now - datetime.fromisoformat(heartbeat) < timedelta(seconds=60))


def locked_source(db, source_id):
    source = db.scalar(
        select(ReleaseSource)
        .where(ReleaseSource.id == source_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if source is None:
        raise HTTPException(404, "No such source.")
    return source


@adapter_router.put("/jobs")
def report_jobs(body: Heartbeat, db: Db, source: Source):
    source = lock_source_for_write(db, source)
    if not source.enabled:
        raise HTTPException(403, "Source disabled.")
    now = datetime.now(UTC)
    previous = source.job_state
    instance = str(body.instance)
    if instance in previous.get("retired", []):
        raise HTTPException(409, "Runner has been replaced.")
    replaced = previous.get("instance") not in (None, instance)
    retired = previous.get("retired", [])
    if replaced:
        retired = [*retired[-31:], previous["instance"]]
    jobs = {}
    for key, report in body.jobs.items():
        job = previous.get("jobs", {}).get(key, {}).copy()
        if replaced and job.get("result") == "running":
            job.update(result="interrupted", finished_at=now.isoformat())
        data = report.model_dump(mode="json")
        queued = job.get("queued")
        if report.run_id is not None:
            if queued and (
                data["request_id"] == queued["id"]
                or report.started_at
                and report.started_at >= datetime.fromisoformat(queued["at"])
            ):
                queued = None
            job.update(data)
        else:
            job.update(label=report.label, next_at=data["next_at"])
        job["queued"] = queued
        jobs[key] = job
    source.job_state = {
        "instance": instance,
        "heartbeat": now.isoformat(),
        "retired": retired,
        "jobs": jobs,
    }
    db.commit()
    pending = [{"job": key, **job["queued"]} for key, job in jobs.items() if job["queued"]]
    return {"pending": sorted(pending, key=lambda item: item["at"])}


@router.get("/source-jobs")
def list_jobs(db: Db, _manager: Manager):
    now = datetime.now(UTC)
    return [
        {
            "source_id": source.id,
            "source": source.label,
            "job": key,
            "enabled": source.enabled,
            "online": online(source.job_state, now),
            **job,
        }
        for source in db.scalars(select(ReleaseSource).order_by(ReleaseSource.name))
        for key, job in sorted(source.job_state.get("jobs", {}).items())
    ]


@router.post("/source-jobs/{source_id}/{job_key}", status_code=202)
def queue_job(source_id: int, job_key: JobKey, db: Db, manager: Admin):
    source = locked_source(db, source_id)
    state = source.job_state
    job = state.get("jobs", {}).get(job_key)
    if job is None:
        raise HTTPException(404, "No such job.")
    now = datetime.now(UTC)
    if not source.enabled or not online(state, now):
        raise HTTPException(409, "Source is disabled or offline.")
    if job.get("queued") or job.get("result") == "running":
        return {"queued": job.get("queued"), "running": job.get("result") == "running"}
    request = {"id": str(uuid4()), "at": now.isoformat()}
    source.job_state = {
        **state,
        "jobs": {**state["jobs"], job_key: {**job, "queued": request}},
    }
    activity.record(
        db, manager, "source.job_requested", ("source", source.id, source.name), job=job_key
    )
    db.commit()
    return {"queued": request, "running": False}
