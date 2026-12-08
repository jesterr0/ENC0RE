"""Refresh the local catalog projection from TMDB-Service.

Implements docs/decisions/0001-catalog-boundary.md:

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


@dataclass(frozen=True)
class ProjectionTable:
    name: str
    columns: str
    source_sql: str
    # (canonical name, definition) for the primary key and every index.
    # Must match enc0re.models.catalog; tests/test_catalog_sync.py checks it.
    primary_key: tuple[str, str]
    indexes: tuple[tuple[str, str], ...] = ()
    # Source tables an older TMDB-Service may not have. When one is missing the
    # projection is left empty instead of failing the refresh.
    optional_sources: tuple[str, ...] = ()


_COUNTRIES = "left(nullif(regexp_replace(upper(origin_country), '[^A-Z,]', '', 'g'), ''), 64)"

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
        # TMDB data occasionally holds two rows for one season number; keep the first.
        source_sql="""
            SELECT DISTINCT ON (series_id, season_number)
                   series_id, season_number, name, air_date::date, episode_count
            FROM series_seasons
            WHERE series_id IS NOT NULL AND season_number IS NOT NULL
            ORDER BY series_id, season_number, id""",
        primary_key=("pk_catalog_season", "(series_id, season_number)"),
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

    with psycopg.connect(catalog_url, connect_timeout=CATALOG_CONNECT_TIMEOUT) as src:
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
                if src.execute("SELECT to_regclass(%s)", (s,)).fetchone()[0] is None
            ]
            if missing:
                log.info("catalog source lacks %s; %s stays empty", ", ".join(missing), t.name)
                dst.commit()
                continue
            with (
                src.cursor().copy(f"COPY ({t.source_sql}) TO STDOUT") as reader,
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
