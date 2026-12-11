"""Staff views of what extensions report, and the weekly points report's schedule."""

from datetime import UTC, datetime

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from enc0re import activity, ops
from enc0re.models import ExtensionStatus, ReleaseSource
from enc0re.settings import set_setting
from enc0re.web.deps import Admin, Db, Manager

router = APIRouter(tags=["ops"])


class ExtensionStatusOut(BaseModel):
    source: str
    source_label: str
    key: str
    label: str
    state: str
    stale: bool
    detail: str | None
    reported_at: datetime


@router.get("/settings/overview/extension-status", response_model=list[ExtensionStatusOut])
def extension_status(db: Db, _manager: Manager) -> list[ExtensionStatusOut]:
    now = datetime.now(UTC)
    rows = db.execute(
        select(ExtensionStatus, ReleaseSource)
        .join(ReleaseSource, ReleaseSource.id == ExtensionStatus.source_id)
        .where(ReleaseSource.enabled.is_(True))
        .order_by(ReleaseSource.name, ExtensionStatus.label)
    ).all()
    out = []
    for row, source in rows:
        state, stale = ops.effective_state(row, now)
        out.append(
            ExtensionStatusOut(
                source=source.name,
                source_label=source.label,
                key=row.key,
                label=row.label,
                state=state,
                stale=stale,
                detail=row.detail,
                reported_at=row.reported_at,
            )
        )
    return out


class PointsReport(BaseModel):
    enabled: bool
    weekday: int = Field(default=0, ge=0, le=6)
    hour: int = Field(default=9, ge=0, le=23)


@router.get("/settings/points-report", response_model=PointsReport)
def get_points_report(db: Db, _manager: Manager) -> PointsReport:
    config = ops.report_config(db)
    return PointsReport(enabled=config is not None, **(config or {}))


@router.put("/settings/points-report", response_model=PointsReport)
def put_points_report(body: PointsReport, db: Db, admin: Admin) -> PointsReport:
    value = {"weekday": body.weekday, "hour": body.hour} if body.enabled else None
    set_setting(db, "ops.points_report", value, actor_id=admin.id)
    # Changing the schedule restarts the clock: no report for a slot already gone.
    set_setting(db, "ops.points_report_last", None, actor_id=admin.id)
    activity.record(db, admin, "settings.points_report", enabled=body.enabled)
    db.commit()
    return body
