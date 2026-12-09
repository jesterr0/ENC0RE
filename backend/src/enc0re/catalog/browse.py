"""Browse: catalog joined with local claim and release state.

One query serves Browse, and later Suggestions and the claim form, so all three
agree on what "available" means (PROJECT_PLAN.md, "Availability").

Units of work:
* movie  -> one row per title             (season_number NULL)
* tv     -> one row per season, number > 0 (specials optional)

A unit "needs" a variant when it has no release and no active claim for that
variant. Suggestions add two filters: `has_variant` keeps units that already
have a release of another variant ("has 1080p, needs 2160p"), and `hidden_for`
drops units a member hid from their Suggestions. Suggestions also exclude movies
staff removed for the group. A unit a manager blocked
(title_block, docs/scope/blocked-titles.md) never "needs" work; in "all" it
carries the block's reason. Results are ordered by popularity (descending, NULLs last), then
tmdb_id, then season_number, which is stable across pages.

Browse doesn't count its results: an exact count checks every title in the
catalog, which costs far more than the page. A page fetches one entry past
`page_size` to learn whether another page follows (`has_more`), and only the
last page knows the total.

`group_series` (TV only) pages by series instead of by season: a page holds
`page_size` series that have at least one matching season, with all of their
matching seasons, and `total` counts series. The series page walks titles in
popularity order and checks for a matching season with EXISTS, so it can stop
after a page's worth of series like the per-season query does.

A series' seasons are TMDB's plus season numbers TMDB doesn't list that have a
claim (any state) or a release (decision 0002: a season number is the
release's own numbering). `_sql` reads them as two sources, `catalog_season` and
`unlisted_season` (UNLISTED_SEASONS_CTE); `listed` is false for the second.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from enc0re.releases import counts_sql
from enc0re.tracker_requests import open_sql

MediaType = Literal["movie", "tv"]
Availability = Literal["needs", "all"]
MAX_PAGE_SIZE = 100

# Season numbers that have a claim (any state) or a release but that TMDB
# doesn't list (decision 0002). Few rows, so a statement computes them once:
# start it with UNLISTED_SEASONS_CTE, then read `unlisted_season`, whose columns
# match catalog_season's.
UNLISTED_SEASONS_CTE = f"""WITH unlisted_season AS MATERIALIZED (
    SELECT u.tmdb_id AS series_id, u.season_number, NULL::text AS name,
           NULL::int AS episode_count, NULL::date AS air_date
    FROM (
        SELECT tmdb_id, season_number FROM claim
        WHERE media_type = 'tv' AND season_number IS NOT NULL
        UNION
        SELECT tmdb_id, season_number FROM release r
        WHERE media_type = 'tv' AND season_number IS NOT NULL AND {counts_sql("r")}
    ) u
    WHERE NOT EXISTS (SELECT 1 FROM catalog_season x
                      WHERE x.series_id = u.tmdb_id AND x.season_number = u.season_number)
)
"""


@dataclass
class SeasonRow:
    season_number: int
    name: str | None
    episode_count: int | None
    air_date: date | None
    listed: bool


def series_seasons(db: Session, tmdb_id: int) -> list[SeasonRow]:
    """One series' seasons: TMDB's plus unlisted ones with a claim or a release."""
    rows = db.execute(
        text(f"""
        SELECT season_number, name, episode_count, air_date, true AS listed
        FROM catalog_season WHERE series_id = :id
        UNION ALL
        SELECT u.season_number, NULL, NULL, NULL, false FROM (
            SELECT season_number FROM claim
            WHERE media_type = 'tv' AND tmdb_id = :id AND season_number IS NOT NULL
            UNION
            SELECT season_number FROM release r
            WHERE media_type = 'tv' AND tmdb_id = :id AND season_number IS NOT NULL
              AND {counts_sql("r")}
        ) u
        WHERE NOT EXISTS (SELECT 1 FROM catalog_season x
                          WHERE x.series_id = :id AND x.season_number = u.season_number)
        ORDER BY 1"""),
        {"id": tmdb_id},
    )
    return [SeasonRow(*r) for r in rows]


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
    exclude_removed: bool = False
    # Keep only units with an open tracker request for this variant (or any).
    requested_only: bool = False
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
    # False for a season TMDB doesn't list (it has a claim or a release); None for movies.
    listed: bool | None
    state: Literal["open", "claimed", "released"]
    claimed_by: str | None
    # A manager's block on the title or this season; None when not blocked.
    blocked_reason: str | None = None
    # The best open tracker request for this unit and variant (highest reward),
    # with how many there are: {"count", "source", "reward_amount", "reward_unit"}.
    request: dict | None = None


@dataclass
class BrowsePage:
    # Known only on the last page (has_more is false); None before it.
    total: int | None
    page: int
    page_size: int
    has_more: bool
    items: list[BrowseItem] = field(default_factory=list)


def _sql(q: BrowseQuery) -> tuple[str, dict]:
    """Return (page SQL, params). Only fixed fragments are interpolated.

    The page holds one entry (a row, or a series with `group_series`) past
    `page_size`, so the caller can tell whether another page follows.

    A series' seasons come from two sources: TMDB's (`catalog_season`) and the
    unlisted ones. Each source is its own branch of a UNION ALL rather than one
    joined union, so the TMDB branch keeps its plan (walk series by popularity,
    stop after a page); the unlisted branch is a handful of rows.
    """
    params: dict = {"mt": q.media_type, "variant": q.variant_key}
    where = ["t.media_type = :mt"]
    tv = q.media_type == "tv"

    if tv:
        where.append("s.season_number >= 0" if q.include_specials else "s.season_number > 0")
        # A season's year is its own air date; fall back to the series' first air date.
        year_expr = "coalesce(s.air_date, t.release_date)"
        sources = [("catalog_season", "true"), ("unlisted_season", "false")]
    else:
        year_expr = "t.release_date"
        sources = [(None, "NULL::boolean")]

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

    def work_match(alias: str, row: str, season_expr: str, variant: str | None = ":variant") -> str:
        return (
            f"{alias}.media_type = {row}.media_type AND {alias}.tmdb_id = {row}.tmdb_id"
            f" AND coalesce({alias}.season_number, -1) = {season_expr}"
            + (f" AND {alias}.variant_key = {variant}" if variant is not None else "")
        )

    def block_match(alias: str, row: str, season_expr: str) -> str:
        """A block on the whole title, or on this season."""
        return (
            f"{alias}.media_type = {row}.media_type AND {alias}.tmdb_id = {row}.tmdb_id"
            f" AND ({alias}.season_number IS NULL OR {alias}.season_number = {season_expr})"
        )

    def request_match(alias: str, row: str, season_expr: str) -> str:
        """An open request for this unit that this variant would answer."""
        return (
            f"{open_sql(alias)} AND {alias}.media_type = {row}.media_type"
            f" AND {alias}.tmdb_id = {row}.tmdb_id"
            f" AND coalesce({alias}.season_number, -1) = {season_expr}"
            f" AND ({alias}.variant_key IS NULL OR {alias}.variant_key = :variant)"
        )

    season_expr = "s.season_number" if tv else "-1"
    if q.has_variant is not None:
        where.append(
            "EXISTS (SELECT 1 FROM release h WHERE "
            + work_match("h", "t", season_expr, ":has_variant")
            + f" AND {counts_sql('h')})"
        )
        params["has_variant"] = q.has_variant
    if q.hidden_for is not None:
        where.append(
            "NOT EXISTS (SELECT 1 FROM hidden_suggestion x WHERE x.user_id = :hidden_for AND "
            + work_match("x", "t", season_expr, None)
            + " AND x.variant_key IN ('', :variant)"
            + ")"
        )
        params["hidden_for"] = q.hidden_for
    if q.exclude_removed and not tv:
        where.append(
            "NOT EXISTS (SELECT 1 FROM suggestion_removal_request m WHERE m.tmdb_id = t.tmdb_id"
            " AND m.decision = 'approved' AND m.restored_at IS NULL)"
        )
    if q.requested_only:
        where.append(
            "EXISTS (SELECT 1 FROM tracker_request k WHERE "
            + request_match("k", "t", season_expr)
            + ")"
        )
    if q.availability == "needs":
        where.append(
            "NOT EXISTS (SELECT 1 FROM claim c WHERE c.state = 'active' AND "
            + work_match("c", "t", season_expr)
            + ")"
        )
        where.append(
            "NOT EXISTS (SELECT 1 FROM release r WHERE "
            + work_match("r", "t", season_expr)
            + f" AND {counts_sql('r')})"
        )
        where.append(
            "NOT EXISTS (SELECT 1 FROM title_block b WHERE "
            + block_match("b", "t", season_expr)
            + ")"
        )

    where_sql = " AND ".join(where)
    params["limit"] = q.page_size + 1
    params["offset"] = (q.page - 1) * q.page_size

    def frm(source: str | None) -> str:
        if source is None:
            return "catalog_title t"
        return f"catalog_title t JOIN {source} s ON s.series_id = t.tmdb_id"

    def rows(source: str | None, listed: str, extra: str = "") -> str:
        season_cols = (
            "s.season_number, s.name AS season_name, s.episode_count, s.air_date"
            if source
            else "NULL::int AS season_number, NULL::text AS season_name,"
            " NULL::int AS episode_count, NULL::date AS air_date"
        )
        return (
            "SELECT t.media_type, t.tmdb_id, t.title, t.release_date, t.popularity,"
            f" t.poster_path, {season_cols}, {listed} AS listed"
            f" FROM {frm(source)} WHERE {where_sql}{extra}"
        )

    order = "popularity DESC NULLS LAST, tmdb_id, season_number"
    # Claim and release state for a page row `u`, computed only for rows returned.
    u_season = "coalesce(u.season_number, -1)"
    outer = f"""
        SELECT u.*,
               EXISTS (SELECT 1 FROM release r WHERE {work_match("r", "u", u_season)}
                         AND {counts_sql("r")}) AS released,
               (SELECT a.username FROM claim c JOIN app_user a ON a.id = c.member_id
                 WHERE c.state = 'active' AND {work_match("c", "u", u_season)}) AS claimed_by,
               (SELECT b.reason FROM title_block b WHERE {block_match("b", "u", u_season)}
                 ORDER BY b.season_number NULLS FIRST LIMIT 1) AS blocked_reason,
               (SELECT jsonb_build_object('count', count(*) OVER (), 'source', rs.label,
                                          'reward_amount', k.reward_amount,
                                          'reward_unit', k.reward_unit)
                  FROM tracker_request k JOIN release_source rs ON rs.id = k.source_id
                 WHERE {request_match("k", "u", u_season)}
                 ORDER BY k.reward_amount DESC NULLS LAST, k.requested_at LIMIT 1) AS request"""
    cte = UNLISTED_SEASONS_CTE if tv else ""

    if tv and q.group_series:
        listed_match, unlisted_match = (
            f"EXISTS (SELECT 1 FROM {src} s WHERE s.series_id = t.tmdb_id AND {where_sql})"
            for src, _ in sources
        )
        has_match = f"{listed_match} OR {unlisted_match}"
        series_page = f"""
            SELECT t.tmdb_id FROM catalog_title t
            WHERE t.media_type = :mt AND ({has_match})
            ORDER BY t.popularity DESC NULLS LAST, t.tmdb_id
            LIMIT :limit OFFSET :offset"""
        in_page = " AND t.tmdb_id IN (SELECT tmdb_id FROM page_series)"
        union = " UNION ALL ".join(rows(src, listed, in_page) for src, listed in sources)
        page_sql = f"""{cte}, page_series AS MATERIALIZED ({series_page})
        {outer} FROM ({union}) u ORDER BY {order}"""
        return page_sql, params

    # Each branch can stop after offset + limit rows; the outer query merges them.
    branch = f" ORDER BY {order} LIMIT :limit + :offset"
    union = " UNION ALL ".join(f"({rows(src, listed)}{branch})" for src, listed in sources)
    page_sql = f"""{cte}
        {outer} FROM ({union}) u
        ORDER BY {order} LIMIT :limit OFFSET :offset"""
    return page_sql, params


def browse(db: Session, q: BrowseQuery) -> BrowsePage:
    page_sql, params = _sql(q)
    rows = db.execute(text(page_sql), params).mappings().all()
    # Entries are rows, or series with group_series (a series' rows are adjacent:
    # both orders start with popularity, then tmdb_id).
    entries = list(dict.fromkeys(r["tmdb_id"] for r in rows)) if q.group_series else rows
    has_more = len(entries) > q.page_size
    if has_more:
        if q.group_series:
            extra = entries[-1]
            rows = [r for r in rows if r["tmdb_id"] != extra]
        else:
            rows = rows[: q.page_size]
    total = None
    if not has_more and (entries or q.page == 1):
        total = (q.page - 1) * q.page_size + len(entries)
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
            listed=r["listed"],
            state="released" if r["released"] else ("claimed" if r["claimed_by"] else "open"),
            claimed_by=r["claimed_by"],
            blocked_reason=r["blocked_reason"],
            request=r["request"],
        )
        for r in rows
    ]
    return BrowsePage(
        total=total, page=q.page, page_size=q.page_size, has_more=has_more, items=items
    )
