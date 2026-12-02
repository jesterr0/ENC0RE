"""Browse: catalog joined with local claim and release state.

One query serves Browse, and later Suggestions and the claim form, so all three
agree on what "needs work" means (PROJECT_PLAN.md, "Availability").

Units of work:
* movie  -> one row per title             (season_number NULL)
* tv     -> one row per season, number > 0 (specials optional)

A unit "needs" a variant when it has no release and no active claim for that
variant. Suggestions add two filters: `has_variant` keeps units that already
have a release of another variant ("has 1080p, needs 2160p"), and `hidden_for`
drops units a member hid from their Suggestions. Results are ordered by popularity (descending, NULLs last), then
tmdb_id, then season_number, which is stable across pages.

`group_series` (TV only) pages by series instead of by season: a page holds
`page_size` series that have at least one matching season, with all of their
matching seasons, and `total` counts series. The series page walks titles in
popularity order and checks for a matching season with EXISTS, so it can stop
after a page's worth of series like the per-season query does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

MediaType = Literal["movie", "tv"]
Availability = Literal["needs", "all"]
MAX_PAGE_SIZE = 100


@dataclass(frozen=True)
class BrowseQuery:
    media_type: MediaType
    variant_key: str
    availability: Availability = "needs"
    genre_id: int | None = None
    year_from: int | None = None
    year_to: int | None = None
    include_specials: bool = False
    # Keep only units with a release of this variant.
    has_variant: str | None = None
    # Drop units this user hid from Suggestions for variant_key.
    hidden_for: int | None = None
    # TV: page by series (see module docstring).
    group_series: bool = False
    page: int = 1
    page_size: int = 50

    def __post_init__(self) -> None:
        if self.page < 1:
            raise ValueError("page must be >= 1")
        if not 1 <= self.page_size <= MAX_PAGE_SIZE:
            raise ValueError(f"page_size must be between 1 and {MAX_PAGE_SIZE}")


@dataclass
class BrowseItem:
    media_type: str
    tmdb_id: int
    title: str | None
    release_date: date | None
    popularity: float | None
    poster_path: str | None
    season_number: int | None
    season_name: str | None
    episode_count: int | None
    # The season's own first air date (TV only); release_date is the series'.
    air_date: date | None
    state: Literal["open", "claimed", "released"]
    claimed_by: str | None


@dataclass
class BrowsePage:
    total: int
    page: int
    page_size: int
    items: list[BrowseItem] = field(default_factory=list)


def _sql(q: BrowseQuery) -> tuple[str, str, dict]:
    """Return (page SQL, count SQL, params). Only fixed fragments are interpolated."""
    params: dict = {"mt": q.media_type, "variant": q.variant_key}
    where = ["t.media_type = :mt"]

    if q.media_type == "tv":
        frm = "catalog_title t JOIN catalog_season s ON s.series_id = t.tmdb_id"
        where.append("s.season_number >= 0" if q.include_specials else "s.season_number > 0")
        season_expr = "s.season_number"
        season_cols = "s.season_number, s.name AS season_name, s.episode_count, s.air_date"
        # A season's year is its own air date; fall back to the series' first air date.
        year_expr = "coalesce(s.air_date, t.release_date)"
        order = "t.popularity DESC NULLS LAST, t.tmdb_id, s.season_number"
    else:
        frm = "catalog_title t"
        season_expr = "-1"
        season_cols = (
            "NULL::int AS season_number, NULL::text AS season_name, NULL::int AS episode_count,"
            " NULL::date AS air_date"
        )
        year_expr = "t.release_date"
        order = "t.popularity DESC NULLS LAST, t.tmdb_id"

    if q.genre_id is not None:
        where.append(
            "EXISTS (SELECT 1 FROM catalog_title_genre g WHERE g.media_type = :mt"
            " AND g.genre_id = :genre AND g.tmdb_id = t.tmdb_id)"
        )
        params["genre"] = q.genre_id
    if q.year_from is not None:
        where.append(f"{year_expr} >= make_date(:year_from, 1, 1)")
        params["year_from"] = q.year_from
    if q.year_to is not None:
        where.append(f"{year_expr} < make_date(:year_to + 1, 1, 1)")
        params["year_to"] = q.year_to

    claim_match = (
        "c.media_type = t.media_type AND c.tmdb_id = t.tmdb_id"
        f" AND coalesce(c.season_number, -1) = {season_expr} AND c.variant_key = :variant"
    )
    release_match = (
        "r.media_type = t.media_type AND r.tmdb_id = t.tmdb_id"
        f" AND coalesce(r.season_number, -1) = {season_expr} AND r.variant_key = :variant"
    )

    if q.has_variant is not None:
        where.append(
            "EXISTS (SELECT 1 FROM release h WHERE h.media_type = t.media_type"
            f" AND h.tmdb_id = t.tmdb_id AND coalesce(h.season_number, -1) = {season_expr}"
            " AND h.variant_key = :has_variant)"
        )
        params["has_variant"] = q.has_variant
    if q.hidden_for is not None:
        where.append(
            "NOT EXISTS (SELECT 1 FROM hidden_suggestion x WHERE x.user_id = :hidden_for"
            " AND x.media_type = t.media_type AND x.tmdb_id = t.tmdb_id"
            f" AND coalesce(x.season_number, -1) = {season_expr} AND x.variant_key = :variant)"
        )
        params["hidden_for"] = q.hidden_for

    if q.availability == "needs":
        where.append(
            f"NOT EXISTS (SELECT 1 FROM claim c WHERE c.state = 'active' AND {claim_match})"
        )
        where.append(f"NOT EXISTS (SELECT 1 FROM release r WHERE {release_match})")

    where_sql = " AND ".join(where)
    params["limit"] = q.page_size
    params["offset"] = (q.page - 1) * q.page_size

    if q.media_type == "tv" and q.group_series:
        # where_sql refers to t and s; inside EXISTS, t is the outer series row.
        has_match = (
            f"EXISTS (SELECT 1 FROM catalog_season s WHERE s.series_id = t.tmdb_id AND {where_sql})"
        )
        series_page = f"""
            SELECT t.tmdb_id FROM catalog_title t
            WHERE t.media_type = :mt AND {has_match}
            ORDER BY t.popularity DESC NULLS LAST, t.tmdb_id
            LIMIT :limit OFFSET :offset"""
        page_sql = f"""
        SELECT t.media_type, t.tmdb_id, t.title, t.release_date, t.popularity, t.poster_path,
               {season_cols},
               EXISTS (SELECT 1 FROM release r WHERE {release_match}) AS released,
               (SELECT u.username FROM claim c JOIN app_user u ON u.id = c.member_id
                 WHERE c.state = 'active' AND {claim_match}) AS claimed_by
        FROM {frm}
        WHERE {where_sql} AND t.tmdb_id IN ({series_page})
        ORDER BY {order}"""
        count_sql = f"SELECT count(*) FROM catalog_title t WHERE t.media_type = :mt AND {has_match}"
        return page_sql, count_sql, params

    page_sql = f"""
        SELECT t.media_type, t.tmdb_id, t.title, t.release_date, t.popularity, t.poster_path,
               {season_cols},
               EXISTS (SELECT 1 FROM release r WHERE {release_match}) AS released,
               (SELECT u.username FROM claim c JOIN app_user u ON u.id = c.member_id
                 WHERE c.state = 'active' AND {claim_match}) AS claimed_by
        FROM {frm}
        WHERE {where_sql}
        ORDER BY {order}
        LIMIT :limit OFFSET :offset"""
    count_sql = f"SELECT count(*) FROM {frm} WHERE {where_sql}"
    return page_sql, count_sql, params


def browse(db: Session, q: BrowseQuery) -> BrowsePage:
    page_sql, count_sql, params = _sql(q)
    total = db.execute(text(count_sql), params).scalar_one()
    rows = db.execute(text(page_sql), params).mappings().all()
    items = [
        BrowseItem(
            media_type=r["media_type"],
            tmdb_id=r["tmdb_id"],
            title=r["title"],
            release_date=r["release_date"],
            popularity=r["popularity"],
            poster_path=r["poster_path"],
            season_number=r["season_number"],
            season_name=r["season_name"],
            episode_count=r["episode_count"],
            air_date=r["air_date"],
            state="released" if r["released"] else ("claimed" if r["claimed_by"] else "open"),
            claimed_by=r["claimed_by"],
        )
        for r in rows
    ]
    return BrowsePage(total=total, page=q.page, page_size=q.page_size, items=items)
