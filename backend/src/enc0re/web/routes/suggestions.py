"""Suggestions: Browse for claimable work, minus what the member hid.

Uses the same browse() query as Browse, with availability "needs", so what is
suggested is exactly what a claim would accept (PROJECT_PLAN.md, "Discover
suggestions").
"""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from enc0re.catalog.browse import MAX_PAGE_SIZE, BrowseQuery, browse
from enc0re.models import CatalogTitle, HiddenSuggestion
from enc0re.settings import MEDIA_TYPE_SCOPE, enabled_scopes
from enc0re.variants import current_profile
from enc0re.web.deps import CurrentUser, Db
from enc0re.web.routes.catalog import BrowseOut
from enc0re.web.routes.claims import WorkIn

router = APIRouter(tags=["suggestions"])

MediaType = Literal["movie", "tv"]


def _check(db: Db, media_type: str, *variants: str | None) -> None:
    if MEDIA_TYPE_SCOPE[media_type] not in enabled_scopes(db):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That scope is not claimable.")
    keys = current_profile(db).keys
    if any(v is not None and v not in keys for v in variants):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown variant.")


@router.get("/suggestions", response_model=BrowseOut)
def suggestions(
    db: Db,
    user: CurrentUser,
    media_type: MediaType,
    variant: str,
    has_variant: str | None = None,
    genre: int | None = None,
    year_from: int | None = Query(default=None, ge=1870, le=2200),
    year_to: int | None = Query(default=None, ge=1870, le=2200),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    group: Literal["season", "series"] = "season",
    requested_only: bool = False,
) -> BrowseOut:
    _check(db, media_type, variant, has_variant)
    if has_variant == variant:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Pick a different variant to compare with."
        )
    result = browse(
        db,
        BrowseQuery(
            media_type=media_type,
            variant_key=variant,
            availability="needs",
            genre_id=genre,
            year_from=year_from,
            year_to=year_to,
            has_variant=has_variant,
            hidden_for=user.id,
            requested_only=requested_only,
            group_series=group == "series",
            page=page,
            page_size=page_size,
        ),
    )
    return BrowseOut.model_validate(result, from_attributes=True)


class HiddenOut(BaseModel):
    media_type: MediaType
    tmdb_id: int
    season_number: int | None
    variant_key: str
    title: str | None


def _match(user_id: int, w: WorkIn):
    season = (
        HiddenSuggestion.season_number.is_(None)
        if w.season_number is None
        else HiddenSuggestion.season_number == w.season_number
    )
    return (
        HiddenSuggestion.user_id == user_id,
        HiddenSuggestion.media_type == w.media_type,
        HiddenSuggestion.tmdb_id == w.tmdb_id,
        season,
        HiddenSuggestion.variant_key == w.variant_key,
    )


@router.post("/suggestions/hide", status_code=status.HTTP_204_NO_CONTENT)
def hide(body: WorkIn, db: Db, user: CurrentUser) -> None:
    """Hide a unit of work from this member's Suggestions. Hiding twice is fine."""
    if (body.season_number is None) != (body.media_type == "movie"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Movies have no season.")
    db.execute(
        insert(HiddenSuggestion)
        .values(user_id=user.id, **body.model_dump(exclude={"qualifiers"}))
        .on_conflict_do_nothing()
    )
    db.commit()


@router.post("/suggestions/unhide", status_code=status.HTTP_204_NO_CONTENT)
def unhide(body: WorkIn, db: Db, user: CurrentUser) -> None:
    """Undo a hide."""
    db.execute(delete(HiddenSuggestion).where(*_match(user.id, body)))
    db.commit()


@router.get("/suggestions/hidden", response_model=list[HiddenOut])
def hidden(db: Db, user: CurrentUser) -> list[HiddenOut]:
    rows = db.execute(
        select(HiddenSuggestion, CatalogTitle.title)
        .outerjoin(
            CatalogTitle,
            (CatalogTitle.media_type == HiddenSuggestion.media_type)
            & (CatalogTitle.tmdb_id == HiddenSuggestion.tmdb_id),
        )
        .where(HiddenSuggestion.user_id == user.id)
        .order_by(HiddenSuggestion.created_at.desc(), HiddenSuggestion.id.desc())
    ).all()
    return [
        HiddenOut(
            media_type=h.media_type,
            tmdb_id=h.tmdb_id,
            season_number=h.season_number,
            variant_key=h.variant_key,
            title=title,
        )
        for h, title in rows
    ]
