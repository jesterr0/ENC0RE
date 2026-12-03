"""Members' releases list: the group's recorded releases and where each was seen."""

from dataclasses import asdict
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from enc0re.models import ReleaseSource
from enc0re.releases import ReleaseFilter, list_releases
from enc0re.variants import current_profile
from enc0re.web.deps import CurrentUser, Db

router = APIRouter(tags=["releases"])


class SeenOnOut(BaseModel):
    source: str
    source_label: str
    url: str | None
    published_at: datetime


class ReleaseOut(BaseModel):
    id: int
    media_type: Literal["movie", "tv"]
    tmdb_id: int
    season_number: int | None
    variant_key: str
    variant_label: str
    title: str
    poster_path: str | None
    name: str | None
    group_tag: str | None
    published_at: datetime | None
    first_seen_at: datetime
    seen_on: list[SeenOnOut]


class SourceRef(BaseModel):
    name: str
    label: str


class VariantRef(BaseModel):
    key: str
    label: str


class ReleasePage(BaseModel):
    items: list[ReleaseOut]
    total: int
    page: int
    page_size: int
    # For the filters.
    sources: list[SourceRef]
    variants: list[VariantRef]


@router.get("/releases", response_model=ReleasePage)
def releases(
    db: Db,
    _user: CurrentUser,
    q: str | None = Query(default=None, max_length=100),
    media_type: Literal["movie", "tv"] | None = None,
    variant_key: str | None = Query(default=None, max_length=255),
    seen_on: str | None = Query(default=None, max_length=32),
    not_seen_on: str | None = Query(default=None, max_length=32),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> ReleasePage:
    total, rows = list_releases(
        db,
        ReleaseFilter(q, media_type, variant_key, seen_on, not_seen_on),
        page=page,
        page_size=page_size,
    )
    return ReleasePage(
        items=[ReleaseOut.model_validate(asdict(r)) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        sources=[
            SourceRef(name=s.name, label=s.label)
            for s in db.scalars(select(ReleaseSource).order_by(ReleaseSource.label))
        ],
        variants=[VariantRef(key=v.key, label=v.label) for v in current_profile(db).variants],
    )
