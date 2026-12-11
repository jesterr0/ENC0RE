"""Suggestions with release readiness, personal hides, and staff removals."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert

from enc0re.catalog.browse import MAX_PAGE_SIZE, BrowseQuery, browse
from enc0re.catalog.suggestions import (
    AvailabilityEvidence,
    SuggestionQuery,
    SuggestionReason,
    ranked_suggestions,
)
from enc0re.models import CatalogTitle, HiddenSuggestion, User
from enc0re.settings import MEDIA_TYPE_SCOPE, enabled_scopes
from enc0re.variants import current_profile
from enc0re.web.deps import CurrentUser, Db
from enc0re.web.routes.catalog import BrowseItemOut
from enc0re.web.routes.claims import MAX_SEASON

router = APIRouter(tags=["suggestions"])

MAX_HIDDEN_PER_MEMBER = 10_000

MediaType = Literal["movie", "tv"]


class SuggestionOut(BrowseItemOut):
    reason: SuggestionReason | None = None
    available_on: date | None = None
    evidence: AvailabilityEvidence | None = None
    requested_variant: str | None = None


class SuggestionsOut(BaseModel):
    # Ranked suggestions always know it; the per-variant view only on its last page.
    total: int | None
    page: int
    page_size: int
    has_more: bool
    items: list[SuggestionOut]
    readiness_available: bool | None = None


@router.get("/suggestions", response_model=SuggestionsOut)
def suggestions(
    db: Db,
    user: CurrentUser,
    media_type: MediaType,
    variant: str | None = None,
    has_variant: str | None = None,
    genre: int | None = None,
    year_from: int | None = Query(default=None, ge=1870, le=2200),
    year_to: int | None = Query(default=None, ge=1870, le=2200),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    group: Literal["season", "series"] = "season",
    requested_only: bool = False,
) -> SuggestionsOut:
    if MEDIA_TYPE_SCOPE[media_type] not in enabled_scopes(db):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That scope is not claimable.")
    keys = current_profile(db).keys
    filters = {
        "media_type": media_type,
        "genre_id": genre,
        "year_from": year_from,
        "year_to": year_to,
        "hidden_for": user.id,
        "requested_only": requested_only,
        "group_series": group == "series",
        "page": page,
        "page_size": page_size,
    }
    if variant is None and has_variant is None:
        return SuggestionsOut.model_validate(
            ranked_suggestions(db, SuggestionQuery(**filters), list(keys))
        )

    # Existing variant-specific clients can still query the old availability view.
    if variant not in keys or (has_variant is not None and has_variant not in keys):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown variant.")
    if has_variant == variant:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Pick a different variant to compare with."
        )
    result = browse(
        db,
        BrowseQuery(
            **filters,
            variant_key=variant,
            availability="needs",
            has_variant=has_variant,
            exclude_removed=True,
        ),
    )
    return SuggestionsOut.model_validate(result, from_attributes=True)


class HideIn(BaseModel):
    media_type: MediaType
    tmdb_id: int = Field(ge=1)
    season_number: int | None = Field(default=None, ge=0, le=MAX_SEASON)
    variant_key: str | None = Field(default=None, min_length=1, max_length=255)

    @model_validator(mode="after")
    def validate_season(self):
        if (self.season_number is None) != (self.media_type == "movie"):
            raise ValueError("Movies must omit the season. TV suggestions require a season.")
        return self

    @property
    def stored_variant(self) -> str:
        # An empty key represents the whole unit and cannot be a claim variant.
        return self.variant_key or ""


class HiddenOut(HideIn):
    title: str | None


HideWork = HideIn | Annotated[list[HideIn], Field(min_length=1, max_length=MAX_SEASON)]


@router.post("/suggestions/hide", status_code=status.HTTP_204_NO_CONTENT)
def hide(body: HideWork, db: Db, user: CurrentUser) -> None:
    """Hide the displayed work in one transaction, including every season on a series card."""
    work = body if isinstance(body, list) else [body]
    # Serialize quota checks for this member and allow idempotent replays.
    db.execute(select(User.id).where(User.id == user.id).with_for_update(key_share=True))
    added = db.scalar(
        insert(HiddenSuggestion)
        .values(
            [{**w.model_dump(), "user_id": user.id, "variant_key": w.stored_variant} for w in work]
        )
        .on_conflict_do_nothing()
        .returning(HiddenSuggestion.id)
    )
    if (
        added is not None
        and db.scalar(
            select(func.count())
            .select_from(HiddenSuggestion)
            .where(HiddenSuggestion.user_id == user.id)
        )
        > MAX_HIDDEN_PER_MEMBER
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You can hide up to {MAX_HIDDEN_PER_MEMBER:,} suggestions. Unhide some first.",
        )
    db.commit()


@router.post("/suggestions/unhide", status_code=status.HTTP_204_NO_CONTENT)
def unhide(body: HideWork, db: Db, user: CurrentUser) -> None:
    """Undo a hide."""
    work = body if isinstance(body, list) else [body]
    db.execute(
        delete(HiddenSuggestion).where(
            HiddenSuggestion.user_id == user.id,
            tuple_(
                HiddenSuggestion.media_type,
                HiddenSuggestion.tmdb_id,
                func.coalesce(HiddenSuggestion.season_number, -1),
                HiddenSuggestion.variant_key,
            ).in_(
                [
                    (
                        w.media_type,
                        w.tmdb_id,
                        w.season_number if w.season_number is not None else -1,
                        w.stored_variant,
                    )
                    for w in work
                ]
            ),
        )
    )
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
            variant_key=h.variant_key or None,
            title=title,
        )
        for h, title in rows
    ]
