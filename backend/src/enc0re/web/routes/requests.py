"""Tracker requests: the members' list, and the managers' review (docs/scope/request-sources.md).

Requests arrive through the release source API (`/api/ingest/v1/requests`);
here members read them and managers answer the ones the worker couldn't match.
Nothing here touches claims.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from enc0re import activity
from enc0re.models import CatalogTitle, TrackerRequest
from enc0re.settings import get_setting, set_setting
from enc0re.tracker_requests import RequestFilter, list_requests, request_sources
from enc0re.web.deps import Admin, CurrentUser, Db, Manager

router = APIRouter(prefix="/requests", tags=["requests"])

MediaType = Literal["movie", "tv"]


class RequestOut(BaseModel):
    id: int
    source: str
    source_label: str
    source_item_id: str
    name: str
    url: str | None
    requested_at: datetime
    state: Literal["open", "pending", "filled"]
    # Enc0re found a release for it, whatever the tracker says.
    fulfilled: bool
    claimed_on_tracker: bool | None
    reward_amount: Decimal | None
    reward_unit: str | None
    # `matched`, or `unresolved` / `pending`: no title yet.
    match_status: str
    match_reason: str | None
    message: str | None
    media_type: MediaType | None
    tmdb_id: int | None
    title: str | None
    season_number: int | None
    episode_number: int | None
    # None: any variant of the title or season.
    variant_key: str | None
    variant_label: str | None
    # Someone in the group has an active claim on this unit.
    claimed_by: str | None


class SourceRef(BaseModel):
    name: str
    label: str


class RequestPage(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[RequestOut]
    # Sources with requests, for the filter.
    sources: list[SourceRef] = []


def page_out(db: Db, f: RequestFilter, page: int, page_size: int) -> RequestPage:
    total, rows = list_requests(db, f, page=page, page_size=page_size)
    return RequestPage(
        total=total,
        page=page,
        page_size=page_size,
        items=[RequestOut.model_validate(r, from_attributes=True) for r in rows],
        sources=[SourceRef(name=n, label=label) for n, label in request_sources(db)],
    )


@router.get("", response_model=RequestPage)
def list_all(
    db: Db,
    _user: CurrentUser,
    state: Literal["open", "pending", "filled"] | None = None,
    source: str | None = Query(default=None, max_length=32),
    media_type: MediaType | None = None,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> RequestPage:
    """Open requests first (highest reward, then oldest), then pending, then filled.
    Requests with no title yet are listed too, still linking to the tracker."""
    return page_out(
        db, RequestFilter(state=state, source=source, media_type=media_type), page, page_size
    )


# ---------------------------------------------------------------- settings


class SettingsOut(BaseModel):
    # The strip of the top open requests above Browse.
    strip: bool


class SettingsPatch(BaseModel):
    strip: bool | None = None


@router.get("/settings", response_model=SettingsOut)
def get_settings(db: Db, _manager: Admin) -> SettingsOut:
    return SettingsOut(strip=bool(get_setting(db, "requests.strip")))


@router.patch("/settings", response_model=SettingsOut)
def patch_settings(body: SettingsPatch, db: Db, manager: Admin) -> SettingsOut:
    with activity.watch_settings(db, manager, "settings.requests", ("requests.strip",)):
        if body.strip is not None:
            set_setting(db, "requests.strip", body.strip, actor_id=manager.id)
    db.commit()
    return SettingsOut(strip=bool(get_setting(db, "requests.strip")))


# ---------------------------------------------------------------- review


@router.get("/review", response_model=RequestPage)
def review(
    db: Db,
    _manager: Manager,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> RequestPage:
    """Requests the worker couldn't match, with the reason."""
    return page_out(db, RequestFilter(unresolved=True), page, page_size)


def _locked(db: Db, request_id: int) -> TrackerRequest:
    q = db.scalar(select(TrackerRequest).where(TrackerRequest.id == request_id).with_for_update())
    if q is None or q.withdrawn_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such request.")
    return q


def _one(db: Db, request_id: int) -> RequestOut:
    db.expire_all()
    _, rows = list_requests(db, RequestFilter(id=request_id), page_size=1)
    return RequestOut.model_validate(rows[0], from_attributes=True)


class TitleIn(BaseModel):
    media_type: MediaType
    tmdb_id: int = Field(ge=1)
    # Series: the season the request is for. A name that says it needs none.
    season_number: int | None = Field(default=None, ge=0, le=9999)


@router.post("/{request_id}/title", response_model=RequestOut)
def set_title(request_id: int, body: TitleIn, db: Db, manager: Manager) -> RequestOut:
    """Tell the matcher which title (and season) a request is for; it matches it again.
    The answer stays with the request when the tracker changes it."""
    q = _locked(db, request_id)
    if body.media_type == "movie" and body.season_number is not None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A movie has no season.")
    title = db.scalar(
        select(CatalogTitle.title).where(
            CatalogTitle.media_type == body.media_type, CatalogTitle.tmdb_id == body.tmdb_id
        )
    )
    if title is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "That title is not in the catalog."
        )
    q.title_set = {
        "media_type": body.media_type,
        "tmdb_id": body.tmdb_id,
        "season_number": body.season_number,
    }
    q.title_set_by = manager.id
    q.dismissed_at = q.dismissed_by = None
    q.match_status = "pending"
    q.match_reason = q.match_detail = q.last_error = None
    q.attempts = 0
    q.next_attempt_at = None
    activity.record(
        db,
        manager,
        "request.title_set",
        ("request", q.id, q.name),
        title=activity.work_label(title, body.media_type, body.tmdb_id, body.season_number),
    )
    db.commit()
    return _one(db, request_id)


class DismissIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


@router.post("/{request_id}/dismiss", response_model=RequestOut)
def dismiss(request_id: int, body: DismissIn, db: Db, manager: Manager) -> RequestOut:
    """Hide a request nobody can act on. It stays hidden until the tracker changes it."""
    q = _locked(db, request_id)
    if q.match_status not in ("unresolved", "pending"):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Only a request waiting for review can be dismissed."
        )
    note = (body.reason or "").strip()
    q.match_status = "dismissed"
    q.dismissed_at = func.now()
    q.dismissed_by = manager.id
    q.match_detail = f"Dismissed by {manager.username}" + (f": {note}" if note else ".")
    activity.record(
        db, manager, "request.dismissed", ("request", q.id, q.name), reason=note or None
    )
    db.commit()
    return _one(db, request_id)
