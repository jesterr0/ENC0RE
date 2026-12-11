"""Browse, title search, genres, variants, and catalog sync status."""

from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select, text, update

from enc0re import activity
from enc0re.catalog.browse import MAX_PAGE_SIZE, BrowseQuery, browse
from enc0re.catalog.search import MAX_LIMIT as SEARCH_MAX_LIMIT
from enc0re.catalog.search import search_titles
from enc0re.catalog.sync import SYNC_LOCK_ID, catalog_next_run
from enc0re.config import get_config
from enc0re.models import CatalogGenre, CatalogSyncState
from enc0re.releases import releases_for_titles
from enc0re.settings import MEDIA_TYPE_SCOPE, enabled_scopes
from enc0re.variants import MAX_ALIASES, CustomValueError, add_custom_value, current_profile
from enc0re.web.deps import Admin, CurrentUser, Db

router = APIRouter(tags=["catalog"])


class RequestedOut(BaseModel):
    count: int
    source: str
    reward_amount: float | None = None
    reward_unit: str | None = None


class BrowseItemOut(BaseModel):
    media_type: str
    tmdb_id: int
    title: str | None
    release_date: date | None
    popularity: float | None
    poster_path: str | None
    season_number: int | None
    season_name: str | None
    episode_count: int | None
    air_date: date | None
    # False for a season TMDB doesn't list that has a claim or a release; None for movies.
    listed: bool | None = None
    state: Literal["open", "claimed", "released"]
    claimed_by: str | None
    blocked_reason: str | None = None
    # The best open tracker request for this unit and variant; None when there is none.
    request: RequestedOut | None = None


class BrowseOut(BaseModel):
    # Known only on the last page (Browse doesn't count, see enc0re.catalog.browse).
    total: int | None
    page: int
    page_size: int
    has_more: bool
    items: list[BrowseItemOut]


class GenreOut(BaseModel):
    id: int
    name: str | None


class VariantOut(BaseModel):
    key: str
    label: str


class CatalogStatusOut(BaseModel):
    configured: bool
    running: bool
    next_at: datetime | None
    requested_at: datetime | None
    last_started_at: datetime | None
    last_success_at: datetime | None
    last_error_at: datetime | None
    last_error: str | None
    title_count: int | None
    season_count: int | None
    duration_seconds: float | None


@router.get("/browse", response_model=BrowseOut)
def browse_catalog(
    db: Db,
    _user: CurrentUser,
    media_type: Literal["movie", "tv"],
    variant: str,
    availability: Literal["needs", "all"] = "needs",
    genre: int | None = None,
    year_from: int | None = Query(default=None, ge=1870, le=2200),
    year_to: int | None = Query(default=None, ge=1870, le=2200),
    include_specials: bool = False,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
    group: Literal["season", "series"] = "season",
    requested_only: bool = False,
) -> BrowseOut:
    if MEDIA_TYPE_SCOPE[media_type] not in enabled_scopes(db):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "This group does not claim movies."
            if media_type == "movie"
            else "This group does not claim seasons.",
        )
    if variant not in current_profile(db).keys:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown variant.")
    result = browse(
        db,
        BrowseQuery(
            media_type=media_type,
            variant_key=variant,
            availability=availability,
            genre_id=genre,
            year_from=year_from,
            year_to=year_to,
            include_specials=include_specials,
            requested_only=requested_only,
            group_series=group == "series",
            page=page,
            page_size=page_size,
        ),
    )
    return BrowseOut.model_validate(result, from_attributes=True)


class SearchSeenOnOut(BaseModel):
    source: str
    source_label: str
    url: str | None
    withdrawn: bool


class SearchReleaseOut(BaseModel):
    id: int
    season_number: int | None
    variant_label: str
    name: str | None
    seen_on: list[SearchSeenOnOut]


class SearchHitOut(BaseModel):
    media_type: str
    tmdb_id: int
    title: str | None
    original_title: str | None
    release_date: date | None
    poster_path: str | None
    season_count: int | None
    active_claims: int
    releases: int
    blocked: bool
    # Newest releases of the title and where each was seen; only with `with_releases`.
    release_list: list[SearchReleaseOut] = []


@router.get("/search", response_model=list[SearchHitOut])
def search_catalog(
    db: Db,
    _user: CurrentUser,
    q: str = Query(max_length=200),
    limit: int = Query(default=10, ge=1, le=SEARCH_MAX_LIMIT),
    with_releases: bool = False,
) -> list[SearchHitOut]:
    """Titles by name, TMDB link or ID, or IMDb ID; only media types the group claims.

    `with_releases` adds each title's newest releases and where they were seen."""
    scopes = enabled_scopes(db)
    media_types = [mt for mt, scope in MEDIA_TYPE_SCOPE.items() if scope in scopes]
    hits = [
        SearchHitOut.model_validate(h, from_attributes=True)
        for h in search_titles(db, q, media_types, limit)
    ]
    if with_releases:
        found = releases_for_titles(db, [(h.media_type, h.tmdb_id) for h in hits if h.releases])
        for h in hits:
            h.release_list = [
                SearchReleaseOut(
                    id=r.id,
                    season_number=r.season_number,
                    variant_label=r.variant_label,
                    name=r.name,
                    seen_on=[
                        SearchSeenOnOut(
                            source=s.source,
                            source_label=s.source_label,
                            url=s.url,
                            withdrawn=s.withdrawn,
                        )
                        for s in r.seen_on
                    ],
                )
                for r in found.get((h.media_type, h.tmdb_id), [])
            ]
    return hits


@router.get("/genres", response_model=list[GenreOut])
def list_genres(db: Db, _user: CurrentUser, media_type: Literal["movie", "tv"]) -> list[GenreOut]:
    rows = db.execute(
        select(CatalogGenre.id, CatalogGenre.name)
        .where(CatalogGenre.media_type == media_type)
        .order_by(CatalogGenre.name)
    ).all()
    return [GenreOut(id=r.id, name=r.name) for r in rows]


@router.get("/variants", response_model=list[VariantOut])
def list_variants(db: Db, _user: CurrentUser) -> list[VariantOut]:
    """Claimable variants of the current profile, in the order the manager defined."""
    return [VariantOut(key=v.key, label=v.label) for v in current_profile(db).variants]


class QualifierValueOut(BaseModel):
    key: str
    label: str
    aliases: list[str] = []
    # Typed in by a member rather than listed by a manager.
    custom: bool = False


class QualifierOut(BaseModel):
    key: str
    label: str
    values: list[QualifierValueOut]


@router.get("/qualifiers", response_model=list[QualifierOut])
def list_qualifiers(db: Db, _user: CurrentUser) -> list[QualifierOut]:
    """Optional qualifiers (cuts, extras) any variant may carry when claimed."""
    profile = current_profile(db)
    return [
        QualifierOut(
            key=q.key,
            label=q.label,
            values=[
                QualifierValueOut(
                    key=v.key,
                    label=v.label,
                    aliases=v.aliases,
                    custom=(q.key, v.key) in profile.custom,
                )
                for v in q.values
            ],
        )
        for q in profile.definition.qualifiers
    ]


class CustomValueIn(BaseModel):
    label: str = Field(min_length=1, max_length=40)
    # More spellings of the cut as release names write it; the label always counts.
    aliases: list[str] = Field(default_factory=list, max_length=MAX_ALIASES)


@router.post(
    "/qualifiers/{qualifier_key}/values", response_model=QualifierValueOut, status_code=201
)
def add_qualifier_value(
    qualifier_key: str, body: CustomValueIn, db: Db, user: CurrentUser, response: Response
) -> QualifierValueOut:
    """Add a cut (or other qualifier value) that is not on the list, then claim with it.

    Matching finds the label and the aliases in release names, as for any value.
    A label already on the list returns that value (200) instead of a new one."""
    try:
        value, created = add_custom_value(db, qualifier_key, body.label, body.aliases, user.id)
    except CustomValueError as exc:
        raise HTTPException(exc.status, exc.message) from None
    if not created:
        response.status_code = status.HTTP_200_OK
    return QualifierValueOut(
        key=value.key,
        label=value.label,
        aliases=value.aliases,
        custom=(qualifier_key, value.key) in current_profile(db).custom,
    )


def _status(db: Db) -> CatalogStatusOut:
    s = db.get(CatalogSyncState, 1)
    configured = bool(get_config().catalog_database_url)
    # A refresh can be started by the worker or CLI. Postgres releases its
    # session lock even if the runner stops before updating the status row.
    running = configured and db.scalar(
        text(
            """
            SELECT EXISTS (
                SELECT 1 FROM pg_locks
                WHERE locktype = 'advisory' AND granted
                AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
                AND classid = :high AND objid = :low AND objsubid = 1
            )
            """
        ),
        {"high": SYNC_LOCK_ID >> 32, "low": SYNC_LOCK_ID & 0xFFFFFFFF},
    )
    return CatalogStatusOut(
        configured=configured,
        running=bool(running),
        next_at=catalog_next_run(db, s, datetime.now(UTC)) if configured else None,
        requested_at=s.requested_at,
        last_started_at=s.last_started_at,
        last_success_at=s.last_success_at,
        last_error_at=s.last_error_at,
        last_error="Catalog refresh failed. See the worker logs." if s.last_error else None,
        title_count=s.title_count,
        season_count=s.season_count,
        duration_seconds=s.duration_seconds,
    )


@router.get("/catalog/status", response_model=CatalogStatusOut)
def catalog_status(db: Db, _user: CurrentUser) -> CatalogStatusOut:
    return _status(db)


@router.post(
    "/catalog/refresh", response_model=CatalogStatusOut, status_code=status.HTTP_202_ACCEPTED
)
def request_refresh(db: Db, manager: Admin) -> CatalogStatusOut:
    """Ask the worker to refresh the catalog on its next poll."""
    db.execute(
        update(CatalogSyncState)
        .where(CatalogSyncState.id == 1)
        .values(requested_at=datetime.now(UTC))
    )
    activity.record(db, manager, "settings.catalog_refresh")
    db.commit()
    return _status(db)
