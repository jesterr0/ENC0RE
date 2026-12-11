"""Admin view of stored log entries (enc0re.logs)."""

import logging
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import select

from enc0re import activity
from enc0re.models import LogEntry
from enc0re.settings import get_setting, set_setting
from enc0re.web.deps import Admin, Db

router = APIRouter(prefix="/settings/logs", tags=["logs"])

LEVELS = {"warning": logging.WARNING, "error": logging.ERROR, "critical": logging.CRITICAL}
MAX_TEXT = 100


class LogOut(BaseModel):
    id: int
    at: datetime
    last_at: datetime
    repeat_count: int
    level: str
    component: str
    logger: str
    message: str
    traceback: str | None


class LogPageOut(BaseModel):
    items: list[LogOut]
    # Pass as before_id to read older entries; null when there are none.
    next_before_id: int | None


class LogConfig(BaseModel):
    retention_days: int = Field(ge=1, le=3650)
    max_rows: int = Field(ge=1000, le=1_000_000)


def _level_name(level: int) -> str:
    return (
        "critical"
        if level >= logging.CRITICAL
        else "error"
        if level >= logging.ERROR
        else ("warning" if level >= logging.WARNING else "info")
    )


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("", response_model=LogPageOut)
def list_logs(
    db: Db,
    _admin: Admin,
    level: Annotated[str | None, Query(pattern="^(warning|error|critical)$")] = None,
    component: Annotated[str | None, Query(max_length=64)] = None,
    q: Annotated[str | None, Query(max_length=MAX_TEXT)] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    before_id: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> LogPageOut:
    """Newest first. `level` is a minimum; `since` and `until` apply to the last occurrence."""
    stmt = select(LogEntry).order_by(LogEntry.id.desc()).limit(limit + 1)
    if level:
        stmt = stmt.where(LogEntry.level >= LEVELS[level])
    if component:
        stmt = stmt.where(LogEntry.component == component)
    if q:
        like = f"%{_escape_like(q)}%"
        stmt = stmt.where(
            LogEntry.message.ilike(like, escape="\\") | LogEntry.traceback.ilike(like, escape="\\")
        )
    if since:
        stmt = stmt.where(LogEntry.last_at >= since)
    if until:
        stmt = stmt.where(LogEntry.last_at <= until)
    if before_id:
        stmt = stmt.where(LogEntry.id < before_id)
    rows = list(db.scalars(stmt))
    more = len(rows) > limit
    rows = rows[:limit]
    return LogPageOut(
        items=[
            LogOut(
                id=row.id,
                at=row.at,
                last_at=row.last_at,
                repeat_count=row.repeat_count,
                level=_level_name(row.level),
                component=row.component,
                logger=row.logger,
                message=row.message,
                traceback=row.traceback,
            )
            for row in rows
        ],
        next_before_id=rows[-1].id if more else None,
    )


@router.get("/components", response_model=list[str])
def list_components(db: Db, _admin: Admin) -> list[str]:
    return list(db.scalars(select(LogEntry.component).distinct().order_by(LogEntry.component)))


@router.get("/config", response_model=LogConfig)
def get_log_config(db: Db, _admin: Admin) -> LogConfig:
    return LogConfig(
        retention_days=get_setting(db, "logs.retention_days"),
        max_rows=get_setting(db, "logs.max_rows"),
    )


@router.put("/config", response_model=LogConfig)
def put_log_config(body: LogConfig, db: Db, admin: Admin) -> LogConfig:
    before = get_log_config(db, admin)
    set_setting(db, "logs.retention_days", body.retention_days, actor_id=admin.id)
    set_setting(db, "logs.max_rows", body.max_rows, actor_id=admin.id)
    if changed := activity.changes(before.model_dump(), body.model_dump()):
        activity.record(db, admin, "settings.logs_config", **changed)
    db.commit()
    return body
