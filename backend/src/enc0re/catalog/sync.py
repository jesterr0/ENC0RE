"""Refresh the local catalog projection from TMDB-Service.

Implements docs/reference/decisions/0001-catalog-boundary.md:

1. Build `<table>_new` copies, stream rows from TMDB-Service with COPY.
2. Add primary keys and indexes under temporary names, then ANALYZE.
3. In one short transaction, drop the old tables, rename the new ones, and
   rename their indexes to the canonical names Alembic created.

Readers never see a half-built catalog. If anything fails, the previous
projection stays in place and the error is recorded in catalog_sync_state.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import psycopg
from sqlalchemy import make_url

from enc0re.config import get_config
from enc0re.settings import get_setting

log = logging.getLogger(__name__)

SYNC_LOCK_ID = 7_340_003
# Refuse to replace a catalog with one that lost more than half its titles;
# that is almost always a broken or half-loaded source.
MIN_KEEP_RATIO = 0.5
# Seconds per address to wait for TMDB-Service's database. Without it an
# unreachable host blocks the worker loop (matching, expiry, events) for as
# long as the OS keeps trying to connect.
CATALOG_CONNECT_TIMEOUT = 10
# TCP keepalives so a TMDB-Service that dies mid-copy (no FIN, e.g. a killed
# host) is noticed in about a minute instead of hanging the worker until the OS
# gives up. Idle 30s + 3 probes x 10s. No statement timeout: a full copy of a
# large catalog can legitimately run for a long time.
CATALOG_KEEPALIVES = {
    "keepalives": 1,
    "keepalives_idle": 30,
    "keepalives_interval": 10,
    "keepalives_count": 3,
}


@dataclass(frozen=True)
class ProjectionTable:
    name: str
    columns: str
    source_sql: str
    # (canonical name, definition) for the primary key and every index.
    # Must match enc0re.models.catalog; tests/test_catalog_sync.py checks it.
    primary_key: tuple[str, str]
    indexes: tuple[tuple[str, str], ...] = ()
    # Source tables older or partial TMDB-Service mirrors may not have.
    optional_sources: tuple[str, ...] = ()
    fallback_sql: str | None = None


_COUNTRIES = "left(nullif(regexp_replace(upper(origin_country), '[^A-Z,]', '', 'g'), ''), 64)"

# TMDB-Service occasionally holds duplicate season numbers. Use the same row
# for Browse and for Suggestions' readiness checks.
_SEASONS_SQL = """
    SELECT DISTINCT ON (series_id, season_number)
           series_id, season_number, name, air_date::date AS air_date, episode_count
    FROM series_seasons
    WHERE series_id IS NOT NULL AND season_number IS NOT NULL
    ORDER BY series_id, season_number, id
"""

_SEASON_BOUNDARIES_SQL = f"""
    SELECT *, min(air_date) OVER (
        PARTITION BY series_id ORDER BY season_number
        ROWS BETWEEN 1 FOLLOWING AND UNBOUNDED FOLLOWING
    ) AS later_season_on
    FROM ({_SEASONS_SQL}) s
    WHERE season_number > 0
"""

PROJECTION_TABLES: tuple[ProjectionTable, ...] = (
    ProjectionTable(
        name="catalog_title",
        columns="media_type, tmdb_id, title, original_title, release_date, original_language, "
        "popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average, status, "
        "runtime, episode_count, origin_country, series_type, last_air_date",
        # origin_country arrives as "US" or "['US', 'GB']"; keep "US,GB".
        # search_key is generated on our side (enc0re.catalog.search).
        source_sql=f"""
            SELECT 'movie', id, title, original_title, release_date::date, original_language,
                   popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average,
                   status, runtime, NULL::integer, {_COUNTRIES}, NULL, NULL::date
            FROM movie
            UNION ALL
            SELECT 'tv', id, name, original_name, first_air_date::date, original_language,
                   popularity, vote_count, imdb_id, poster_path, overview, tagline, vote_average,
                   status, NULL::integer, number_of_episodes, {_COUNTRIES}, left(type, 64),
                   last_air_date::date
            FROM series""",
        primary_key=("pk_catalog_title", "(media_type, tmdb_id)"),
        indexes=(
            (
                "ix_catalog_title_browse",
                "(media_type, popularity DESC NULLS LAST, tmdb_id)",
            ),
            # Matching resolves sightings that only carry an IMDb ID.
            ("ix_catalog_title_imdb_id", "(imdb_id)"),
            # Title search (enc0re.catalog.search).
            ("ix_catalog_title_search_key", "USING gin (search_key gin_trgm_ops)"),
        ),
    ),
    ProjectionTable(
        name="catalog_genre",
        columns="media_type, id, name",
        source_sql="""
            SELECT 'movie', id, name FROM movie_genres
            UNION ALL
            SELECT 'tv', id, name FROM series_genres""",
        primary_key=("pk_catalog_genre", "(media_type, id)"),
    ),
    ProjectionTable(
        name="catalog_title_genre",
        columns="media_type, genre_id, tmdb_id",
        source_sql="""
            SELECT 'movie', genre_id, movie_id FROM movie_genres_assoc
            UNION ALL
            SELECT 'tv', genre_id, series_id FROM series_genres_assoc""",
        primary_key=("pk_catalog_title_genre", "(media_type, genre_id, tmdb_id)"),
    ),
    ProjectionTable(
        name="catalog_season",
        columns="series_id, season_number, name, air_date, episode_count",
        source_sql=_SEASONS_SQL,
        primary_key=("pk_catalog_season", "(series_id, season_number)"),
    ),
    ProjectionTable(
        name="catalog_movie_availability",
        columns="tmdb_id, digital_on, physical_on",
        source_sql="""
            SELECT movie_id,
                   (min(release_date) FILTER (WHERE type = 4))::date AS digital_on,
                   (min(release_date) FILTER (WHERE type = 5))::date AS physical_on
            FROM movie_release_dates
            WHERE movie_id IS NOT NULL AND release_date IS NOT NULL AND type IN (4, 5)
            GROUP BY movie_id""",
        primary_key=("pk_catalog_movie_availability", "(tmdb_id)"),
        optional_sources=("movie_release_dates",),
    ),
    ProjectionTable(
        name="catalog_season_availability",
        columns="series_id, season_number, ready_on, finale_known",
        source_sql=f"""
            WITH readiness AS (
                SELECT s.series_id, s.season_number,
                       CASE WHEN last.season_number = s.season_number
                                AND last.episode_number = s.episode_count
                                AND last.air_date::date >= s.air_date
                                AND (last.episode_type IN ('finale', 'series_finale')
                                     OR t.status IN ('Ended', 'Canceled'))
                            THEN last.air_date::date END AS finale_on,
                       CASE WHEN s.later_season_on > s.air_date THEN s.later_season_on END
                           AS next_season_on
                FROM ({_SEASON_BOUNDARIES_SQL}) s JOIN series t ON t.id = s.series_id
                LEFT JOIN series_last_episode_to_air last ON last.id = t.last_episode_to_air_id
                LEFT JOIN series_next_episode_to_air upcoming ON upcoming.id = t.next_episode_to_air_id
                WHERE s.episode_count > 0 AND upcoming.season_number IS DISTINCT FROM s.season_number
            )
            SELECT series_id, season_number, coalesce(finale_on, next_season_on) AS ready_on,
                   finale_on IS NOT NULL AS finale_known
            FROM readiness WHERE finale_on IS NOT NULL OR next_season_on IS NOT NULL""",
        primary_key=("pk_catalog_season_availability", "(series_id, season_number)"),
        optional_sources=("series_last_episode_to_air", "series_next_episode_to_air"),
        fallback_sql=f"""
            SELECT series_id, season_number, later_season_on AS ready_on, false AS finale_known
            FROM ({_SEASON_BOUNDARIES_SQL}) s
            WHERE episode_count > 0 AND later_season_on > air_date""",
    ),
    ProjectionTable(
        name="catalog_episode_group_part",
        columns="part_id, series_id, group_id, group_name, group_type, part_order, name, "
        "episode_count, first_season_number, first_episode_number, last_season_number, "
        "last_episode_number, air_date",
        source_sql="""
            SELECT p.id, g.series_id, g.id, g.name, g.type, p.part_order, p.name,
                   p.episode_count, p.first_season_number, p.first_episode_number,
                   p.last_season_number, p.last_episode_number, p.air_date::date
            FROM series_episode_group_parts p
            JOIN series_episode_groups g ON g.id = p.group_id
            WHERE g.series_id IS NOT NULL""",
        primary_key=("pk_catalog_episode_group_part", "(part_id)"),
        indexes=(("ix_catalog_episode_group_part_series_id", "(series_id)"),),
        # Added in TMDB-Service's episode-groups change (decision 0002).
        optional_sources=("series_episode_groups", "series_episode_group_parts"),
    ),
)


class CatalogNotConfigured(RuntimeError):
    pass


class SyncRefused(RuntimeError):
    pass


def libpq_url(sqlalchemy_url: str) -> str:
    """Turn 'postgresql+psycopg://…' into a plain libpq URL for psycopg."""
    return (
        make_url(sqlalchemy_url).set(drivername="postgresql").render_as_string(hide_password=False)
    )


def _set_state(conn: psycopg.Connection, **fields) -> None:
    assignments = ", ".join(f"{k} = %({k})s" for k in fields)
    conn.execute(f"UPDATE catalog_sync_state SET {assignments} WHERE id = 1", fields)
    conn.commit()


def refresh_catalog(claims_url: str | None = None, catalog_url: str | None = None) -> dict | None:
    """Run one full refresh. Returns stats, or None if another refresh holds the lock.

    Raises CatalogNotConfigured when no catalog URL is set. Other failures are
    recorded in catalog_sync_state and re-raised.
    """
    cfg = get_config()
    claims_url = libpq_url(claims_url or cfg.database_url)
    catalog_url = catalog_url or cfg.catalog_database_url
    if not catalog_url:
        raise CatalogNotConfigured("ENC0RE_CATALOG_DATABASE_URL is not set.")
    catalog_url = libpq_url(catalog_url)

    with psycopg.connect(claims_url) as dst:
        got_lock = dst.execute("SELECT pg_try_advisory_lock(%s)", (SYNC_LOCK_ID,)).fetchone()[0]
        dst.commit()
        if not got_lock:
            log.info("catalog refresh already running elsewhere; skipping")
            return None
        try:
            _set_state(dst, last_started_at=datetime.now(UTC))
            try:
                stats = _refresh(dst, catalog_url)
            except Exception as exc:
                dst.rollback()
                _drop_new_tables(dst)
                _set_state(
                    dst,
                    last_error_at=datetime.now(UTC),
                    last_error=f"{type(exc).__name__}: {exc}"[:2000],
                    requested_at=None,
                )
                raise
            _set_state(
                dst,
                last_success_at=datetime.now(UTC),
                last_error=None,
                last_error_at=None,
                requested_at=None,
                title_count=stats["titles"],
                season_count=stats["seasons"],
                duration_seconds=stats["seconds"],
            )
            return stats
        finally:
            dst.execute("SELECT pg_advisory_unlock(%s)", (SYNC_LOCK_ID,))
            dst.commit()


def _drop_new_tables(dst: psycopg.Connection) -> None:
    for t in PROJECTION_TABLES:
        dst.execute(f"DROP TABLE IF EXISTS {t.name}_new")
    dst.commit()


def _refresh(dst: psycopg.Connection, catalog_url: str) -> dict:
    started = time.perf_counter()
    _drop_new_tables(dst)

    with psycopg.connect(
        catalog_url, connect_timeout=CATALOG_CONNECT_TIMEOUT, **CATALOG_KEEPALIVES
    ) as src:
        # A consistent snapshot across all source tables, read-only.
        src.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for t in PROJECTION_TABLES:
            # UNLOGGED while loading (fast), switched to LOGGED before the swap.
            # INCLUDING GENERATED: catalog_title.search_key is computed as rows load.
            dst.execute(
                f"CREATE UNLOGGED TABLE {t.name}_new"
                f" (LIKE {t.name} INCLUDING DEFAULTS INCLUDING GENERATED)"
            )
            missing = [
                s
                for s in t.optional_sources
                if not src.execute(
                    "SELECT has_table_privilege(to_regclass(%s), 'SELECT')", (s,)
                ).fetchone()[0]
            ]
            source_sql = t.fallback_sql if missing else t.source_sql
            if missing:
                log.info("catalog source cannot read %s for %s", ", ".join(missing), t.name)
            if source_sql is None:
                dst.commit()
                continue
            with (
                src.cursor().copy(f"COPY ({source_sql}) TO STDOUT") as reader,
                dst.cursor().copy(f"COPY {t.name}_new ({t.columns}) FROM STDIN") as writer,
            ):
                for chunk in reader:
                    writer.write(chunk)
            dst.commit()
        src.rollback()

    for t in PROJECTION_TABLES:
        pk_name, pk_cols = t.primary_key
        dst.execute(f"ALTER TABLE {t.name}_new ADD CONSTRAINT {pk_name}__new PRIMARY KEY {pk_cols}")
        for ix_name, ix_cols in t.indexes:
            dst.execute(f"CREATE INDEX {ix_name}__new ON {t.name}_new {ix_cols}")
        dst.execute(f"ALTER TABLE {t.name}_new SET LOGGED")
        dst.execute(f"ANALYZE {t.name}_new")
        dst.commit()

    titles = dst.execute("SELECT count(*) FROM catalog_title_new").fetchone()[0]
    seasons = dst.execute("SELECT count(*) FROM catalog_season_new").fetchone()[0]
    current = dst.execute("SELECT count(*) FROM catalog_title").fetchone()[0]
    if current and titles < current * MIN_KEEP_RATIO:
        raise SyncRefused(
            f"New catalog has {titles} titles, less than half of the current {current}. "
            "Keeping the current catalog."
        )

    _swap(dst)
    return {
        "titles": titles,
        "seasons": seasons,
        "seconds": round(time.perf_counter() - started, 2),
    }


def _swap(dst: psycopg.Connection, attempts: int = 5) -> None:
    """Swap in one transaction. Retries if readers hold locks too long."""
    for attempt in range(1, attempts + 1):
        try:
            dst.execute("SET LOCAL lock_timeout = '5s'")
            for t in PROJECTION_TABLES:
                pk_name, _ = t.primary_key
                dst.execute(f"DROP TABLE {t.name}")
                dst.execute(f"ALTER TABLE {t.name}_new RENAME TO {t.name}")
                dst.execute(f"ALTER TABLE {t.name} RENAME CONSTRAINT {pk_name}__new TO {pk_name}")
                for ix_name, _ in t.indexes:
                    dst.execute(f"ALTER INDEX {ix_name}__new RENAME TO {ix_name}")
            dst.commit()
            return
        except psycopg.errors.LockNotAvailable:
            dst.rollback()
            log.warning("catalog swap waited too long for locks (attempt %s)", attempt)
            time.sleep(attempt)
    raise SyncRefused("Could not acquire locks to swap the catalog tables.")


def catalog_next_run(db, state, now: datetime) -> datetime:
    if state.requested_at is not None:
        return now
    last_attempt = max(
        (stamp for stamp in (state.last_success_at, state.last_error_at) if stamp), default=None
    )
    if last_attempt is None:
        return now
    hours = float(get_setting(db, "catalog.refresh_interval_hours"))
    if state.last_error_at == last_attempt:
        return last_attempt + timedelta(minutes=min(30, hours * 60))
    return last_attempt + timedelta(hours=hours)
