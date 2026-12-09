"""Rank release-ready movies and seasons missing from the group's catalog."""

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from enc0re.catalog.browse import MediaType
from enc0re.releases import counts_sql
from enc0re.tracker_requests import open_sql

RECENT_DAYS = 90
BACKFILL_MIN_VOTES = 10

SuggestionReason = Literal["requested", "recent", "missing"]
AvailabilityEvidence = Literal["digital", "physical", "season"]


@dataclass
class SuggestionQuery:
    media_type: MediaType
    hidden_for: int
    group_series: bool
    requested_only: bool
    genre_id: int | None
    year_from: int | None
    year_to: int | None
    page: int
    page_size: int


def ranked_suggestions(db: Session, q: SuggestionQuery, variant_keys: list[str]) -> dict:
    tv = q.media_type == "tv"
    season = "s.season_number" if tv else "-1"
    if tv:
        source = """
            JOIN catalog_season_availability a ON a.series_id = t.tmdb_id
            JOIN catalog_season s USING (series_id, season_number)
        """
        readiness = "a.ready_on < CURRENT_DATE"
        available_on = "a.ready_on"
        recent = "a.finale_known AND a.ready_on >= CURRENT_DATE - :recent_days"
        availability_table = "catalog_season_availability"
        evidence = "'season'"
        shown_date = "s.air_date"
        details = (
            "s.season_number, s.name AS season_name, s.episode_count, s.air_date, true AS listed"
        )
        page_details = """
            JOIN catalog_season s ON s.series_id = t.tmdb_id AND s.season_number = r.unit_season
        """
    else:
        source = "JOIN catalog_movie_availability a ON a.tmdb_id = t.tmdb_id"
        available_on = "least(a.digital_on, a.physical_on)"
        readiness = f"{available_on} <= CURRENT_DATE"
        recent = f"{available_on} >= CURRENT_DATE - :recent_days"
        availability_table = "catalog_movie_availability"
        evidence = "CASE WHEN a.digital_on = r.available_on THEN 'digital' ELSE 'physical' END"
        shown_date = "t.release_date"
        details = """
            NULL::int AS season_number, NULL::text AS season_name, NULL::int AS episode_count,
            NULL::date AS air_date, NULL::boolean AS listed
        """
        page_details = source

    def unit(alias: str) -> str:
        return (
            f"{alias}.media_type = :mt AND {alias}.tmdb_id = t.tmdb_id"
            f" AND coalesce({alias}.season_number, -1) = {season}"
        )

    where = [
        "t.media_type = :mt",
        readiness,
        f"NOT EXISTS (SELECT 1 FROM release rel WHERE {unit('rel')} AND {counts_sql('rel')})",
        f"NOT EXISTS (SELECT 1 FROM claim c WHERE {unit('c')} AND c.state = 'active')",
        f"NOT EXISTS (SELECT 1 FROM hidden_suggestion h WHERE {unit('h')} AND h.user_id = :user)",
        "NOT EXISTS (SELECT 1 FROM title_block b WHERE b.media_type = :mt"
        f" AND b.tmdb_id = t.tmdb_id AND (b.season_number IS NULL OR b.season_number = {season}))",
    ]
    if not tv:
        where.append(
            "NOT EXISTS (SELECT 1 FROM suggestion_removal_request m WHERE m.tmdb_id = t.tmdb_id"
            " AND m.decision = 'approved' AND m.restored_at IS NULL)"
        )
    if q.requested_only:
        where.append("k.tmdb_id IS NOT NULL")
    else:
        runtime = "" if tv else " AND t.runtime > 0"
        where.append(
            "(k.tmdb_id IS NOT NULL OR (t.poster_path IS NOT NULL"
            f" AND t.title IS NOT NULL{runtime} AND ({recent}"
            " OR t.vote_count >= :min_votes)))"
        )
    if q.genre_id is not None:
        where.append(
            "EXISTS (SELECT 1 FROM catalog_title_genre g WHERE g.media_type = :mt"
            " AND g.genre_id = :genre AND g.tmdb_id = t.tmdb_id)"
        )
    if q.year_from is not None:
        where.append(f"{shown_date} >= make_date(:year_from, 1, 1)")
    if q.year_to is not None:
        where.append(f"{shown_date} < make_date(:year_to + 1, 1, 1)")

    # Rank each series by its best matching season. Use identical ordering for
    # page selection and rendering so the seasons of a series stay together.
    rank = "priority, recent_on DESC NULLS LAST, popularity DESC NULLS LAST, tmdb_id, unit_season"
    grouped = tv and q.group_series
    entries = (
        f"SELECT DISTINCT ON (tmdb_id) * FROM ranked ORDER BY tmdb_id, {rank}"
        if grouped
        else "SELECT * FROM ranked"
    )
    page_match = "p.tmdb_id = r.tmdb_id"
    if not grouped:
        page_match += " AND p.unit_season = r.unit_season"
    page_order = ", ".join(f"p.{key}" for key in rank.split(", "))

    statement = text(f"""
        WITH requests AS (
            SELECT DISTINCT ON (k.tmdb_id, coalesce(k.season_number, -1))
                   k.tmdb_id, coalesce(k.season_number, -1) AS unit_season, k.variant_key,
                   jsonb_build_object(
                       'count', count(*) OVER (PARTITION BY k.tmdb_id, k.season_number),
                       'source', rs.label, 'reward_amount', k.reward_amount,
                       'reward_unit', k.reward_unit
                   ) AS request
            FROM tracker_request k JOIN release_source rs ON rs.id = k.source_id
            WHERE k.media_type = :mt AND k.tmdb_id IS NOT NULL AND {open_sql("k")}
              AND k.match_status = 'matched'
              AND (k.variant_key IS NULL OR k.variant_key = ANY(:variants))
            ORDER BY k.tmdb_id, coalesce(k.season_number, -1),
                     k.requested_at, k.id
        ), ranked AS MATERIALIZED (
            SELECT t.tmdb_id, {season} AS unit_season, t.popularity,
                   {available_on} AS available_on,
                   CASE WHEN {recent} THEN {available_on} END AS recent_on,
                   CASE WHEN k.tmdb_id IS NOT NULL THEN 0
                        WHEN {recent} THEN 1
                        ELSE 2 END AS priority
            FROM catalog_title t {source}
            LEFT JOIN requests k ON k.tmdb_id = t.tmdb_id AND k.unit_season = {season}
            WHERE {" AND ".join(where)}
        ), entries AS MATERIALIZED ({entries}),
        page_entries AS (
            SELECT * FROM entries ORDER BY {rank} LIMIT :limit OFFSET :offset
        ), page_items AS (
            SELECT t.media_type, t.tmdb_id, t.title, t.release_date, t.popularity,
                   t.poster_path, {details}, k.request, k.variant_key AS requested_variant,
                   r.available_on, {evidence} AS evidence, 'open' AS state, NULL AS claimed_by,
                   CASE r.priority WHEN 0 THEN 'requested'
                                   WHEN 1 THEN 'recent' ELSE 'missing' END AS reason,
                   row_number() OVER (ORDER BY {page_order}, r.priority,
                                      r.recent_on DESC NULLS LAST, r.unit_season) AS position
            FROM page_entries p JOIN ranked r ON {page_match}
            JOIN catalog_title t ON t.media_type = :mt AND t.tmdb_id = r.tmdb_id
            {page_details}
            LEFT JOIN requests k ON k.tmdb_id = r.tmdb_id AND k.unit_season = r.unit_season
        )
        SELECT totals.total, EXISTS (SELECT 1 FROM {availability_table}) AS readiness_available,
               items.* FROM (SELECT count(*) AS total FROM entries) totals
        LEFT JOIN page_items items ON true ORDER BY items.position
    """)
    rows = (
        db.execute(
            statement,
            {
                "mt": q.media_type,
                "user": q.hidden_for,
                "variants": variant_keys,
                "recent_days": RECENT_DAYS,
                "min_votes": BACKFILL_MIN_VOTES,
                "genre": q.genre_id,
                "year_from": q.year_from,
                "year_to": q.year_to,
                "limit": q.page_size,
                "offset": (q.page - 1) * q.page_size,
            },
        )
        .mappings()
        .all()
    )
    return {
        "total": rows[0]["total"],
        "page": q.page,
        "page_size": q.page_size,
        "has_more": q.page * q.page_size < rows[0]["total"],
        "readiness_available": rows[0]["readiness_available"],
        "items": [row for row in rows if row["tmdb_id"] is not None],
    }
