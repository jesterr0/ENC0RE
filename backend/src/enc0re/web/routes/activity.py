"""Manager activity log (docs/scope/activity-log.md): who did what, when.

Managers only. Entries are written by `enc0re.activity.record()` from the
routes that change things; this router only reads them.
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from enc0re import activity
from enc0re.web.deps import Db, Manager

router = APIRouter(tags=["activity"])


class EntryOut(BaseModel):
    id: int
    at: datetime
    actor_id: int | None
    actor_name: str
    action: str
    area: str
    # The sentence after the actor's name; "{target}" marks the target.
    sentence: str
    target_type: str
    target_id: int | None
    target_label: str
    details: dict[str, Any]


class AreaOut(BaseModel):
    key: str
    name: str


class ActorOut(BaseModel):
    id: int
    username: str


class ActivityPageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[EntryOut]
    areas: list[AreaOut]
    actors: list[ActorOut]
    # The filtered target's newest recorded name (null without a target filter).
    target_label: str | None


def _target(value: str | None) -> tuple[str | None, int | None]:
    """`member:5`, or a bare type such as `site`."""
    if not value:
        return None, None
    kind, _, ident = value.partition(":")
    if kind not in activity.TARGET_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown target type.")
    if not ident:
        return kind, None
    try:
        return kind, int(ident)
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "A target is type:number."
        ) from None


def _day(value: date | None, *, end: bool = False) -> datetime | None:
    """A day in UTC; `end` gives the start of the next day (the range includes it)."""
    if value is None:
        return None
    start = datetime.combine(value, time.min, tzinfo=UTC)
    return start + timedelta(days=1) if end else start


@router.get("/activity", response_model=ActivityPageOut)
def get_activity(
    db: Db,
    _manager: Manager,
    area: str | None = Query(default=None),
    actor: int | None = Query(default=None),
    target: str | None = Query(default=None, max_length=40),
    since: date | None = Query(default=None, alias="from"),
    until: date | None = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1, le=100_000),
) -> ActivityPageOut:
    if area is not None and area not in activity.AREAS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown area.")
    target_type, target_id = _target(target)
    f = activity.Filter(
        area=area,
        actor_id=actor,
        target_type=target_type,
        target_id=target_id,
        since=_day(since),
        until=_day(until, end=True),
    )
    rows, total = activity.list_entries(db, f, page)
    return ActivityPageOut(
        total=total,
        page=page,
        page_size=activity.PAGE_SIZE,
        items=[
            EntryOut(
                id=e.id,
                at=e.at,
                actor_id=e.actor_id,
                actor_name=e.actor_name,
                action=e.action,
                area=activity.ACTIONS[e.action].area,
                sentence=activity.ACTIONS[e.action].sentence,
                target_type=e.target_type,
                target_id=e.target_id,
                target_label=e.target_label,
                details=e.details,
            )
            for e in rows
        ],
        areas=[AreaOut(key=a, name=activity.AREA_NAMES[a]) for a in activity.AREAS],
        actors=[ActorOut(id=i, username=n) for i, n in activity.actors(db)],
        target_label=activity.target_label(db, target_type, target_id) if target_type else None,
    )
