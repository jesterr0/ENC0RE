"""The catalog projection refresh (from backend/tests/test_catalog_sync.py), run
through `enc0re catalog-refresh` and the worker against a fake TMDB-Service
database built from backend/tests/fixtures/tmdb_service_schema.sql."""

import re
import subprocess

import psycopg
import pytest

from conftest import ADMIN_URL, DB_NAME, ROOT, command, db_url, eventually, server_env

SOURCE_DB = f"{DB_NAME}_tmdb"
SCHEMA = ROOT / "backend" / "tests" / "fixtures" / "tmdb_service_schema.sql"
PROJECTION = {
    "catalog_title": "media_type, tmdb_id",
    "catalog_genre": "media_type, id",
    "catalog_title_genre": "media_type, genre_id, tmdb_id",
    "catalog_season": "series_id, season_number",
    "catalog_movie_availability": "tmdb_id",
    "catalog_season_availability": "series_id, season_number",
    "catalog_episode_group_part": "part_id",
}


@pytest.fixture
def source(db):
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"DROP DATABASE IF EXISTS {SOURCE_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {SOURCE_DB}")
    with psycopg.connect(db_url(SOURCE_DB), autocommit=True) as conn:
        conn.execute(SCHEMA.read_text())
        yield conn


def refresh(catalog_url: str | None = None) -> tuple[int, str]:
    env = {**server_env(0), "ENC0RE_CATALOG_DATABASE_URL": catalog_url or db_url(SOURCE_DB)}
    done = subprocess.run([*command("catalog-refresh")], env=env, cwd=ROOT / "parity",
                          capture_output=True, text=True, timeout=120)
    return done.returncode, done.stdout.strip()


def stats(out: str) -> str:
    return re.sub(r"'seconds': [\d.]+", "'seconds': <s>", out)


def seed(conn, movies: int = 6, series: int = 4) -> None:
    """Small TMDB-Service catalog. Movie and series ids overlap on purpose."""
    conn.execute("INSERT INTO movie_genres VALUES (18, 'Drama'), (35, 'Comedy')")
    conn.execute("INSERT INTO series_genres VALUES (18, 'Drama'), (10765, 'Sci-Fi & Fantasy')")
    for i in range(1, movies + 1):
        conn.execute("INSERT INTO movie (id, title, original_title, release_date, popularity, vote_count)"
                     " VALUES (%s, %s, %s, %s, %s, 10)", (i, f"Movie {i}", f"Movie {i}", f"20{i:02d}-05-01 00:00", float(i)))
        conn.execute("INSERT INTO movie_genres_assoc VALUES (%s, %s)", (i, 18 if i % 2 else 35))
    season_id = 1
    for i in range(1, series + 1):
        conn.execute("INSERT INTO series (id, name, original_name, first_air_date, popularity)"
                     " VALUES (%s, %s, %s, '2010-01-01', %s)", (i, f"Series {i}", f"Series {i}", float(i * 2)))
        conn.execute("INSERT INTO series_genres_assoc VALUES (%s, 18)", (i,))
        for n in range(0, 3):
            conn.execute("INSERT INTO series_seasons (id, series_id, season_number, name, episode_count, air_date)"
                         " VALUES (%s, %s, %s, %s, 10, %s)", (season_id, i, n, f"Season {n}", f"201{n}-01-01"))
            season_id += 1


def seed_details(conn) -> None:
    """Title details, availability dates, a finale and episode groups."""
    conn.execute("UPDATE movie SET origin_country = '[''US'', ''GB'']', title = 'Amélie & Co.' WHERE id = 1")
    conn.execute("UPDATE series SET origin_country = 'JP', type = 'Scripted', status = 'Ended',"
                 " last_air_date = '2014-03-31 00:00' WHERE id = 1")
    conn.execute("INSERT INTO movie_release_dates VALUES (1, 1, 'US', 4, '2021-02-01'), (2, 1, 'GB', 4, '2021-01-15'),"
                 " (3, 1, 'US', 5, '2021-03-01'), (4, 2, 'US', 3, '2021-01-01')")
    conn.execute("INSERT INTO series_last_episode_to_air VALUES (1, 2, 10, 'finale', '2014-03-31')")
    conn.execute("INSERT INTO series_next_episode_to_air VALUES (1, 2)")
    conn.execute("UPDATE series SET last_episode_to_air_id = 1 WHERE id = 1")
    conn.execute("UPDATE series SET next_episode_to_air_id = 1 WHERE id = 2")
    conn.execute("INSERT INTO series_episode_groups (id, name, type, series_id)"
                 " VALUES ('g6', 'Seasons', 6, 1), ('g5', 'Story Arcs', 5, 1)")
    conn.execute(
        "INSERT INTO series_episode_group_parts (id, name, part_order, episode_count,"
        " first_season_number, first_episode_number, last_season_number, last_episode_number,"
        " air_date, group_id) VALUES"
        " ('p1', 'Season 1', 1, 28, 1, 1, 1, 28, '2023-09-29 00:00', 'g6'),"
        " ('p2', 'Season 2', 2, 10, 1, 29, 1, 38, '2026-01-16 00:00', 'g6'),"
        " ('a1', 'Arc 1', 1, 6, 1, 1, 1, 6, NULL, 'g5'),"
        " ('a2', 'Arc 1.5', 1.5, 1, 1, 7, 1, 7, NULL, 'g5')")


def projection(db) -> dict:
    return {t: [list(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY {order}")]
            for t, order in PROJECTION.items()}


def state(db) -> list:
    row = db.execute("SELECT requested_at, last_started_at, last_success_at, last_error_at, last_error,"
                     " title_count, season_count, duration_seconds FROM catalog_sync_state").fetchone()
    return [v is not None for v in row[:4]] + [row[4] is not None, row[5], row[6], row[7] is not None]


def index_defs(db) -> dict:
    return {r[0]: r[1] for r in db.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = ANY(%s)", (list(PROJECTION),))}


def leftovers(db) -> int:
    return db.execute("SELECT count(*) FROM pg_tables WHERE tablename LIKE '%%\\_new'").fetchone()[0]


def test_refresh_copies_catalog(db, source, snapshot):
    seed(source)
    seed_details(source)
    # TMDB data glitch: a duplicate row for series 1 season 1.
    source.execute("INSERT INTO series_seasons (id, series_id, season_number, name) VALUES (999, 1, 1, 'dup')")
    before = index_defs(db)
    db.execute("UPDATE catalog_sync_state SET requested_at = now()")
    code, out = refresh()
    snapshot("result", [code, stats(out)])
    snapshot("projection", projection(db))
    snapshot("state", state(db))
    snapshot("same indexes", index_defs(db) == before)
    snapshot("leftovers", leftovers(db))


def test_refresh_without_optional_tables(db, source, snapshot):
    """An older TMDB-Service: no episode groups, no release dates, no next/last episodes."""
    seed(source)
    for t in ("series_episode_group_parts", "series_episode_groups", "movie_release_dates"):
        source.execute(f"DROP TABLE {t}")
    source.execute("ALTER TABLE series DROP COLUMN last_episode_to_air_id, DROP COLUMN next_episode_to_air_id")
    source.execute("DROP TABLE series_last_episode_to_air, series_next_episode_to_air")
    code, out = refresh()
    snapshot("result", [code, stats(out)])
    snapshot("projection", projection(db))


def test_refresh_twice_replaces_data(db, source, snapshot):
    seed(source)
    refresh()
    source.execute("UPDATE movie SET title = 'Renamed' WHERE id = 1")
    source.execute("DELETE FROM movie_genres_assoc WHERE movie_id = 2")
    code, _ = refresh()
    snapshot("result", code)
    snapshot("titles", [list(r) for r in db.execute(
        "SELECT title, search_key FROM catalog_title WHERE media_type = 'movie' ORDER BY tmdb_id")])
    snapshot("movie genres", db.execute(
        "SELECT count(*) FROM catalog_title_genre WHERE media_type = 'movie'").fetchone()[0])


def test_refresh_refuses_to_lose_most_of_the_catalog(db, source, snapshot):
    seed(source, movies=20, series=4)
    refresh()
    source.execute("DELETE FROM movie WHERE id > 2")
    code, _ = refresh()
    snapshot("failed", code != 0)
    snapshot("kept", db.execute("SELECT count(*) FROM catalog_title").fetchone()[0])
    snapshot("state", state(db))
    snapshot("error names the reason",
             "less than half" in db.execute("SELECT last_error FROM catalog_sync_state").fetchone()[0])
    snapshot("leftovers", leftovers(db))


def test_unreachable_source_keeps_catalog(db, source, snapshot):
    seed(source)
    refresh()
    db.execute("UPDATE catalog_sync_state SET requested_at = now()")
    code, _ = refresh(db_url(f"{DB_NAME}_does_not_exist"))
    snapshot("failed", code != 0)
    snapshot("kept", db.execute("SELECT count(*) FROM catalog_title").fetchone()[0])
    snapshot("state", state(db))
    snapshot("status", db.execute("SELECT last_error IS NOT NULL FROM catalog_sync_state").fetchone()[0])


def test_worker_refreshes_when_asked(db, source, snapshot):
    """The worker refreshes after its pass when a manager asked (or when due)."""
    seed(source)
    db.execute("UPDATE catalog_sync_state SET requested_at = now()")
    env = {**server_env(0), "ENC0RE_WORKER_POLL_SECONDS": "1", "ENC0RE_CATALOG_DATABASE_URL": db_url(SOURCE_DB)}
    proc = subprocess.Popen([*command("worker", "--no-migrate")], env=env, cwd=ROOT / "parity",
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert eventually(lambda: db.execute(
            "SELECT last_success_at IS NOT NULL FROM catalog_sync_state").fetchone()[0], 60)
        snapshot("state", state(db))
        snapshot("titles", db.execute("SELECT count(*) FROM catalog_title").fetchone()[0])
    finally:
        proc.terminate()
        proc.wait(timeout=30)
