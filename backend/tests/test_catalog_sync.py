"""Catalog projection refresh (docs/reference/decisions/0001-catalog-boundary.md)."""

import psycopg
import pytest
from sqlalchemy import text

from enc0re.catalog.sync import (
    PROJECTION_TABLES,
    CatalogNotConfigured,
    SyncRefused,
    refresh_catalog,
)
from enc0re.models import CatalogSyncState


def seed_source(conn: psycopg.Connection, movies: int = 6, series: int = 4) -> None:
    """Small TMDB-Service catalog. Movie and series ids overlap on purpose."""
    conn.execute("INSERT INTO movie_genres VALUES (18, 'Drama'), (35, 'Comedy')")
    conn.execute("INSERT INTO series_genres VALUES (18, 'Drama'), (10765, 'Sci-Fi & Fantasy')")
    for i in range(1, movies + 1):
        conn.execute(
            "INSERT INTO movie (id, title, original_title, release_date, popularity, vote_count)"
            " VALUES (%s, %s, %s, %s, %s, 10)",
            (i, f"Movie {i}", f"Movie {i}", f"20{i:02d}-05-01 00:00", float(i)),
        )
        conn.execute("INSERT INTO movie_genres_assoc VALUES (%s, %s)", (i, 18 if i % 2 else 35))
    season_id = 1
    for i in range(1, series + 1):
        conn.execute(
            "INSERT INTO series (id, name, original_name, first_air_date, popularity)"
            " VALUES (%s, %s, %s, '2010-01-01', %s)",
            (i, f"Series {i}", f"Series {i}", float(i * 2)),
        )
        conn.execute("INSERT INTO series_genres_assoc VALUES (%s, 18)", (i,))
        for n in range(0, 3):
            conn.execute(
                "INSERT INTO series_seasons (id, series_id, season_number, name, episode_count)"
                " VALUES (%s, %s, %s, %s, 10)",
                (season_id, i, n, f"Season {n}"),
            )
            season_id += 1
    conn.commit()


def test_refresh_copies_catalog(source, db):
    seed_source(source)
    # TMDB data glitch: a duplicate row for series 1 season 1.
    source.execute(
        "INSERT INTO series_seasons (id, series_id, season_number, name) VALUES (999, 1, 1, 'dup')"
    )
    source.commit()

    stats = refresh_catalog()
    assert stats["titles"] == 10
    assert stats["seasons"] == 12  # duplicate dropped

    rows = db.execute(
        text("SELECT media_type, tmdb_id, title FROM catalog_title WHERE tmdb_id = 1 ORDER BY 1")
    ).all()
    assert [tuple(r) for r in rows] == [("movie", 1, "Movie 1"), ("tv", 1, "Series 1")]
    assert (
        db.execute(
            text("SELECT name FROM catalog_season WHERE series_id = 1 AND season_number = 1")
        ).scalar_one()
        == "Season 1"
    )
    assert db.execute(text("SELECT count(*) FROM catalog_genre")).scalar_one() == 4

    state = db.get(CatalogSyncState, 1)
    assert state.last_success_at is not None
    assert state.title_count == 10
    assert state.last_error is None


def _index_defs(db) -> dict[str, str]:
    names = tuple(t.name for t in PROJECTION_TABLES)
    rows = db.execute(
        text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = ANY(:names)"),
        {"names": list(names)},
    ).all()
    return {r.indexname: r.indexdef for r in rows}


def seed_frieren_groups(conn: psycopg.Connection) -> None:
    """Series 1 gets a "Seasons" group: Season 2 = S1E29-S1E38 (Frieren's shape)."""
    conn.execute(
        "INSERT INTO series_episode_groups (id, name, type, series_id)"
        " VALUES ('g6', 'Seasons', 6, 1), ('g5', 'Story Arcs', 5, 1)"
    )
    conn.execute(
        "INSERT INTO series_episode_group_parts (id, name, part_order, episode_count,"
        " first_season_number, first_episode_number, last_season_number, last_episode_number,"
        " air_date, group_id) VALUES"
        " ('p1', 'Season 1', 1, 28, 1, 1, 1, 28, '2023-09-29 00:00', 'g6'),"
        " ('p2', 'Season 2', 2, 10, 1, 29, 1, 38, '2026-01-16 00:00', 'g6'),"
        " ('a1', 'Arc 1', 1, 6, 1, 1, 1, 6, NULL, 'g5'),"
        " ('a2', 'Arc 1.5', 1.5, 1, 1, 7, 1, 7, NULL, 'g5')"
    )
    conn.commit()


def test_refresh_copies_title_details_and_builds_search_keys(source, db):
    seed_source(source)
    source.execute(
        "UPDATE movie SET origin_country = '[''US'', ''GB'']', title = 'Amélie & Co.' WHERE id = 1"
    )
    source.execute(
        "UPDATE series SET origin_country = 'JP', type = 'Scripted',"
        " last_air_date = '2014-03-31 00:00' WHERE id = 1"
    )
    source.commit()
    refresh_catalog()
    rows = db.execute(
        text(
            "SELECT media_type, origin_country, series_type, last_air_date::text, search_key"
            " FROM catalog_title WHERE tmdb_id = 1 ORDER BY media_type"
        )
    ).all()
    assert [tuple(r) for r in rows] == [
        ("movie", "US,GB", None, None, "amelieandco|movie1"),
        ("tv", "JP", "Scripted", "2014-03-31", "series1|series1"),
    ]


def test_refresh_copies_episode_group_parts(source, db):
    seed_source(source)
    seed_frieren_groups(source)
    refresh_catalog()
    rows = db.execute(
        text(
            "SELECT part_id, series_id, group_name, group_type, part_order, name,"
            " first_episode_number, last_episode_number, air_date::text"
            " FROM catalog_episode_group_part ORDER BY part_id"
        )
    ).all()
    assert [tuple(r) for r in rows] == [
        ("a1", 1, "Story Arcs", 5, 1, "Arc 1", 1, 6, None),
        ("a2", 1, "Story Arcs", 5, 1.5, "Arc 1.5", 7, 7, None),
        ("p1", 1, "Seasons", 6, 1, "Season 1", 1, 28, "2023-09-29"),
        ("p2", 1, "Seasons", 6, 2, "Season 2", 29, 38, "2026-01-16"),
    ]


def test_refresh_without_episode_group_tables(source, db):
    """An older TMDB-Service has no episode groups: the refresh still works."""
    seed_source(source)
    for t in ("series_episode_group_parts", "series_episode_groups"):
        source.execute(f"ALTER TABLE {t} RENAME TO {t}_hidden")
    source.commit()
    try:
        stats = refresh_catalog()
        assert stats["titles"] == 10
        assert db.execute(text("SELECT count(*) FROM catalog_episode_group_part")).scalar() == 0
    finally:
        for t in ("series_episode_group_parts", "series_episode_groups"):
            source.execute(f"ALTER TABLE {t}_hidden RENAME TO {t}")
        source.commit()


def test_refresh_keeps_migration_index_definitions(source, db):
    """The swap must leave exactly the indexes Alembic created (same names and definitions)."""
    before = _index_defs(db)
    assert "ix_catalog_title_browse" in before
    seed_source(source)
    refresh_catalog()
    db.rollback()
    assert _index_defs(db) == before


def test_refresh_twice_replaces_data(source, db):
    seed_source(source)
    refresh_catalog()
    source.execute("UPDATE movie SET title = 'Renamed' WHERE id = 1")
    source.commit()
    refresh_catalog()
    title = db.execute(
        text("SELECT title FROM catalog_title WHERE media_type = 'movie' AND tmdb_id = 1")
    ).scalar_one()
    assert title == "Renamed"


def test_refresh_refuses_to_lose_most_of_the_catalog(source, db):
    seed_source(source, movies=20, series=4)
    refresh_catalog()
    source.execute("DELETE FROM movie WHERE id > 2")
    source.commit()

    with pytest.raises(SyncRefused):
        refresh_catalog()
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM catalog_title")).scalar_one() == 24
    state = db.get(CatalogSyncState, 1)
    assert "SyncRefused" in state.last_error
    assert state.last_success_at is not None
    # No staging tables left behind.
    leftover = db.execute(
        text("SELECT count(*) FROM pg_tables WHERE tablename LIKE '%\\_new'")
    ).scalar_one()
    assert leftover == 0


def test_unreachable_source_keeps_catalog_and_records_error(source, db):
    seed_source(source)
    refresh_catalog()
    with pytest.raises(psycopg.OperationalError):
        refresh_catalog(catalog_url="postgresql://postgres:postgres@localhost:5432/does_not_exist")
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM catalog_title")).scalar_one() == 10
    assert db.get(CatalogSyncState, 1).last_error is not None


def test_silent_source_times_out(source, db, monkeypatch):
    """A host that accepts the connection but never answers must not block the
    worker loop: the refresh fails after the connect timeout."""
    import socket
    import time

    from enc0re.catalog import sync

    seed_source(source)
    refresh_catalog()
    monkeypatch.setattr(sync, "CATALOG_CONNECT_TIMEOUT", 2)  # libpq's minimum
    with socket.socket() as silent:
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        port = silent.getsockname()[1]
        started = time.monotonic()
        with pytest.raises(psycopg.OperationalError):
            refresh_catalog(catalog_url=f"postgresql://u:p@127.0.0.1:{port}/catalog")
        assert time.monotonic() - started < 15
    db.rollback()
    assert db.execute(text("SELECT count(*) FROM catalog_title")).scalar_one() == 10


def test_not_configured(monkeypatch):
    from enc0re.config import get_config

    monkeypatch.setenv("ENC0RE_CATALOG_DATABASE_URL", "")
    get_config.cache_clear()
    try:
        with pytest.raises(CatalogNotConfigured):
            refresh_catalog()
    finally:
        monkeypatch.undo()
        get_config.cache_clear()
