# /// script
# requires-python = ">=3.12"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Milestone 0 catalog spike.

Compares three ways to combine the shared TMDB-Service catalog with one
installation's local claim and release state:

  A  claims tables live in a schema inside the TMDB-Service database and join
     the catalog tables directly (bundled topology only).
  A+ same as A, with the two indexes TMDB-Service does not create today.
  B  the claims database keeps a small indexed projection of the catalog,
     refreshed from TMDB-Service, and joins it locally.
  C  the claims database reads the TMDB-Service tables through postgres_fdw.

Prerequisite: run 01_tmdb_catalog.sql against database spike_tmdb.

Usage:  uv run spike/run_spike.py [--dsn-base postgresql://postgres:postgres@localhost:5432]
Output: spike/results/summary.md, spike/results/results.json, spike/results/plans/
"""

from __future__ import annotations

import argparse
import io
import json
import random
import statistics
import time
from pathlib import Path

import psycopg

HERE = Path(__file__).parent
RESULTS = HERE / "results"
PAGE = 50
RUNS = 5
GENRE_DRAMA = 18
GENRE_TV_WESTERN = 37
GENRE_THRILLER = 53

# ---------------------------------------------------------------- local state


def build_local_rows(tmdb: psycopg.Connection) -> tuple[list[tuple], list[tuple]]:
    """Deterministic claim and release rows for one installation.

    Releases are biased toward popular titles, as a real group's catalogue is,
    so the first pages of "still needs work" must skip many rows.
    """
    rng = random.Random(42)
    top_movies = [
        r[0]
        for r in tmdb.execute(
            "SELECT id FROM movie ORDER BY popularity DESC, id LIMIT 60000"
        )
    ]
    top_seasons = tmdb.execute(
        """SELECT ss.series_id, ss.season_number FROM series_seasons ss
           JOIN series s ON s.id = ss.series_id
           WHERE ss.season_number > 0
           ORDER BY s.popularity DESC, s.id, ss.season_number LIMIT 40000"""
    ).fetchall()

    releases: set[tuple] = set()
    # movies: 1080p for ~70% of the top 20k and ~10% of the next 40k; 2160p for a subset
    for rank, mid in enumerate(top_movies):
        p1080 = 0.7 if rank < 20000 else 0.1
        if rng.random() < p1080:
            releases.add(("movie", mid, None, "res=1080p"))
            if rng.random() < 0.3:
                releases.add(("movie", mid, None, "res=2160p"))
    for rank, (sid, sn) in enumerate(top_seasons):
        if rng.random() < (0.6 if rank < 15000 else 0.1):
            releases.add(("tv", sid, sn, "res=1080p"))
            if rng.random() < 0.2:
                releases.add(("tv", sid, sn, "res=2160p"))

    claims: list[tuple] = []
    seen_active: set[tuple] = set()

    def add_claims(pool, media_type, n_active, n_history):
        for i in range(n_active + n_history):
            item = rng.choice(pool)
            tmdb_id, season = (item, None) if media_type == "movie" else item
            variant = rng.choice(["res=1080p", "res=1080p", "res=2160p"])
            key = (media_type, tmdb_id, season, variant)
            active = i < n_active and key not in releases and key not in seen_active
            if active:
                seen_active.add(key)
            state = "active" if active else rng.choice(["completed", "canceled", "expired"])
            claims.append((media_type, tmdb_id, season, variant, state))

    add_claims(top_movies, "movie", 1000, 20000)
    add_claims(top_seasons, "tv", 600, 10000)
    return claims, sorted(releases, key=repr)


LOCAL_DDL = """
CREATE TABLE {s}.claim (
    id bigserial PRIMARY KEY,
    media_type text NOT NULL CHECK (media_type IN ('movie', 'tv')),
    tmdb_id bigint NOT NULL,
    season_number integer,
    variant_key text NOT NULL,
    state text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX claim_one_active ON {s}.claim
    (media_type, tmdb_id, coalesce(season_number, -1), variant_key)
    WHERE state = 'active';
CREATE TABLE {s}.release (
    id bigserial PRIMARY KEY,
    media_type text NOT NULL,
    tmdb_id bigint NOT NULL,
    season_number integer,
    variant_key text NOT NULL
);
CREATE INDEX release_work ON {s}.release
    (media_type, tmdb_id, coalesce(season_number, -1), variant_key);
"""


def load_local(conn: psycopg.Connection, schema: str, claims, releases) -> None:
    conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    conn.execute(f"CREATE SCHEMA {schema}")
    conn.execute(LOCAL_DDL.format(s=schema))
    with conn.cursor() as cur:
        with cur.copy(
            f"COPY {schema}.claim (media_type, tmdb_id, season_number, variant_key, state) FROM STDIN"
        ) as cp:
            for row in claims:
                cp.write_row(row)
        with cur.copy(
            f"COPY {schema}.release (media_type, tmdb_id, season_number, variant_key) FROM STDIN"
        ) as cp:
            for row in releases:
                cp.write_row(row)
    conn.execute(f"ANALYZE {schema}.claim")
    conn.execute(f"ANALYZE {schema}.release")


# ---------------------------------------------------------------- option B projection

PROJECTION_DDL = """
DROP TABLE IF EXISTS catalog_title_new, catalog_title_genre_new, catalog_season_new;
CREATE UNLOGGED TABLE catalog_title_new (
    media_type text NOT NULL,
    tmdb_id bigint NOT NULL,
    title text,
    original_title text,
    release_date date,
    original_language text,
    popularity double precision,
    vote_count bigint,
    imdb_id text,
    poster_path text
);
CREATE UNLOGGED TABLE catalog_title_genre_new (
    media_type text NOT NULL,
    genre_id integer NOT NULL,
    tmdb_id bigint NOT NULL
);
CREATE UNLOGGED TABLE catalog_season_new (
    series_id bigint NOT NULL,
    season_number integer NOT NULL,
    air_date date,
    episode_count integer
);
"""

PROJECTION_INDEXES = """
ALTER TABLE catalog_title_new ADD PRIMARY KEY (media_type, tmdb_id);
CREATE INDEX ON catalog_title_new (media_type, popularity DESC, tmdb_id);
ALTER TABLE catalog_title_genre_new ADD PRIMARY KEY (media_type, genre_id, tmdb_id);
ALTER TABLE catalog_season_new ADD PRIMARY KEY (series_id, season_number);
ALTER TABLE catalog_title_new SET LOGGED;
ALTER TABLE catalog_title_genre_new SET LOGGED;
ALTER TABLE catalog_season_new SET LOGGED;
ANALYZE catalog_title_new;
ANALYZE catalog_title_genre_new;
ANALYZE catalog_season_new;
"""

PROJECTION_SWAP = """
DROP TABLE IF EXISTS catalog_title, catalog_title_genre, catalog_season;
ALTER TABLE catalog_title_new RENAME TO catalog_title;
ALTER TABLE catalog_title_genre_new RENAME TO catalog_title_genre;
ALTER TABLE catalog_season_new RENAME TO catalog_season;
"""

PROJECTION_SOURCES = [
    (
        "catalog_title_new",
        """SELECT 'movie', id, title, original_title, release_date::date, original_language,
                  popularity, vote_count, imdb_id, poster_path FROM movie
           UNION ALL
           SELECT 'tv', id, name, original_name, first_air_date::date, original_language,
                  popularity, vote_count, imdb_id, poster_path FROM series""",
    ),
    (
        "catalog_title_genre_new",
        """SELECT 'movie', genre_id, movie_id FROM movie_genres_assoc
           UNION ALL SELECT 'tv', genre_id, series_id FROM series_genres_assoc""",
    ),
    (
        "catalog_season_new",
        "SELECT series_id, season_number, air_date::date, episode_count FROM series_seasons",
    ),
]


def refresh_projection(tmdb: psycopg.Connection, claims_db: psycopg.Connection) -> dict:
    """Full refresh: stream from TMDB-Service with COPY, build, index, swap."""
    timings = {}
    t0 = time.perf_counter()
    claims_db.execute(PROJECTION_DDL)
    for table, select in PROJECTION_SOURCES:
        t = time.perf_counter()
        with tmdb.cursor().copy(f"COPY ({select}) TO STDOUT") as src:
            with claims_db.cursor().copy(f"COPY {table} FROM STDIN") as dst:
                for chunk in src:
                    dst.write(chunk)
        timings[f"copy {table}"] = round(time.perf_counter() - t, 1)
    t = time.perf_counter()
    claims_db.execute(PROJECTION_INDEXES)
    timings["index + analyze"] = round(time.perf_counter() - t, 1)
    t = time.perf_counter()
    claims_db.execute(PROJECTION_SWAP)
    claims_db.commit()
    timings["swap"] = round(time.perf_counter() - t, 2)
    timings["total"] = round(time.perf_counter() - t0, 1)
    size = claims_db.execute(
        """SELECT pg_size_pretty(sum(pg_total_relation_size(c.oid)))
           FROM pg_class c WHERE c.relname IN ('catalog_title','catalog_title_genre','catalog_season')"""
    ).fetchone()[0]
    timings["size"] = size
    return timings


# ---------------------------------------------------------------- queries

# Templates for options A, A+ and C, which read TMDB-Service's own tables.
# {cat} = schema holding the catalog tables, {loc} = schema holding claim/release.
NEEDS = """NOT EXISTS (SELECT 1 FROM {loc}.claim c WHERE c.state = 'active'
              AND c.media_type = '{mt}' AND c.tmdb_id = {idcol}
              AND coalesce(c.season_number, -1) = {season} AND c.variant_key = '{v}')
          AND NOT EXISTS (SELECT 1 FROM {loc}.release r
              WHERE r.media_type = '{mt}' AND r.tmdb_id = {idcol}
              AND coalesce(r.season_number, -1) = {season} AND r.variant_key = '{v}')"""

HAS_RELEASE = """EXISTS (SELECT 1 FROM {loc}.release r
              WHERE r.media_type = '{mt}' AND r.tmdb_id = {idcol}
              AND coalesce(r.season_number, -1) = {season} AND r.variant_key = '{v}')"""


def q_direct(kind: str, genre: int | None, variant: str, offset: int | None,
             year: tuple[int, int] | None = None, have: str | None = None) -> str:
    """Return SQL for options A/A+/C. offset None means count(*)."""
    if kind == "tv":
        frm = "{cat}.series s JOIN {cat}.series_seasons ss ON ss.series_id = s.id"
        where = ["ss.season_number > 0"]
        if genre:
            where.append(f"EXISTS (SELECT 1 FROM {{cat}}.series_genres_assoc ga WHERE ga.series_id = s.id AND ga.genre_id = {genre})")
        idcol, season = "s.id", "ss.season_number"
        cols, order = "s.id, ss.season_number", "s.popularity DESC, s.id, ss.season_number"
    else:
        frm = "{cat}.movie m"
        where = []
        if genre:
            where.append(f"EXISTS (SELECT 1 FROM {{cat}}.movie_genres_assoc ga WHERE ga.movie_id = m.id AND ga.genre_id = {genre})")
        if year:
            where.append(f"m.release_date >= '{year[0]}-01-01' AND m.release_date < '{year[1] + 1}-01-01'")
        idcol, season = "m.id", "-1"
        cols, order = "m.id, NULL::int", "m.popularity DESC, m.id"
    mt = kind
    where.append(NEEDS.format(loc="{loc}", mt=mt, idcol=idcol, season=season, v=variant))
    if have:
        where.append(HAS_RELEASE.format(loc="{loc}", mt=mt, idcol=idcol, season=season, v=have))
    w = " AND ".join(where)
    if offset is None:
        return f"SELECT count(*) FROM {frm} WHERE {w}"
    return f"SELECT {cols} FROM {frm} WHERE {w} ORDER BY {order} LIMIT {PAGE} OFFSET {offset}"


def q_projection(kind: str, genre: int | None, variant: str, offset: int | None,
                 year: tuple[int, int] | None = None, have: str | None = None) -> str:
    """Return SQL for option B (local projection)."""
    where = [f"t.media_type = '{kind}'"]
    if genre:
        where.append(f"EXISTS (SELECT 1 FROM catalog_title_genre g WHERE g.media_type = '{kind}' AND g.genre_id = {genre} AND g.tmdb_id = t.tmdb_id)")
    if kind == "tv":
        frm = "catalog_title t JOIN catalog_season ss ON ss.series_id = t.tmdb_id"
        where.append("ss.season_number > 0")
        season = "ss.season_number"
        cols, order = "t.tmdb_id, ss.season_number", "t.popularity DESC, t.tmdb_id, ss.season_number"
    else:
        frm = "catalog_title t"
        if year:
            where.append(f"t.release_date >= '{year[0]}-01-01' AND t.release_date < '{year[1] + 1}-01-01'")
        season = "-1"
        cols, order = "t.tmdb_id, NULL::int", "t.popularity DESC, t.tmdb_id"
    where.append(NEEDS.format(loc="public", mt=kind, idcol="t.tmdb_id", season=season, v=variant))
    if have:
        where.append(HAS_RELEASE.format(loc="public", mt=kind, idcol="t.tmdb_id", season=season, v=have))
    w = " AND ".join(where)
    if offset is None:
        return f"SELECT count(*) FROM {frm} WHERE {w}"
    return f"SELECT {cols} FROM {frm} WHERE {w} ORDER BY {order} LIMIT {PAGE} OFFSET {offset}"


QUERIES = [
    # (name, kind, genre, variant, offset, year, have)
    ("tv Drama needs 1080p, page 1", "tv", GENRE_DRAMA, "res=1080p", 0, None, None),
    ("tv Drama needs 1080p, page 20", "tv", GENRE_DRAMA, "res=1080p", 19 * PAGE, None, None),
    ("tv Drama needs 1080p, page 200", "tv", GENRE_DRAMA, "res=1080p", 199 * PAGE, None, None),
    ("tv Drama needs 1080p, total count", "tv", GENRE_DRAMA, "res=1080p", None, None, None),
    ("tv Western needs 1080p, page 1", "tv", GENRE_TV_WESTERN, "res=1080p", 0, None, None),
    ("tv Drama has 1080p, needs 2160p (suggestions)", "tv", GENRE_DRAMA, "res=2160p", 0, None, "res=1080p"),
    ("movie Drama needs 2160p, page 1", "movie", GENRE_DRAMA, "res=2160p", 0, None, None),
    ("movie Drama needs 2160p, page 200", "movie", GENRE_DRAMA, "res=2160p", 199 * PAGE, None, None),
    ("movie Thriller 2000-2010 needs 2160p, page 1", "movie", GENRE_THRILLER, "res=2160p", 0, (2000, 2010), None),
    ("movie all needs 1080p, page 1", "movie", None, "res=1080p", 0, None, None),
    ("movie all needs 1080p, total count", "movie", None, "res=1080p", None, None, None),
]


def time_query(conn: psycopg.Connection, sql: str) -> tuple[float, list, dict]:
    """Warm up once, then return median ms of RUNS runs, the rows, and plan stats."""
    t = time.perf_counter()
    rows = conn.execute(sql).fetchall()
    first_ms = (time.perf_counter() - t) * 1000
    if first_ms > 5000:
        # Too slow to matter; do not spend minutes repeating it or analyzing it.
        plan = "\n".join(r[0] for r in conn.execute(f"EXPLAIN {sql}").fetchall())
        return first_ms, rows, {"shared_hit": None, "shared_read": None,
                                "plan_text": f"single cold run, {first_ms:.0f} ms\n{plan}"}
    samples = []
    for _ in range(RUNS):
        t = time.perf_counter()
        conn.execute(sql).fetchall()
        samples.append((time.perf_counter() - t) * 1000)
    plan = conn.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}").fetchone()[0][0]
    text_plan = "\n".join(
        r[0] for r in conn.execute(f"EXPLAIN (ANALYZE, BUFFERS) {sql}").fetchall()
    )
    top = plan["Plan"]
    stats = {
        "shared_hit": top.get("Shared Hit Blocks", 0),
        "shared_read": top.get("Shared Read Blocks", 0),
        "plan_text": text_plan,
    }
    return statistics.median(samples), rows, stats


# ---------------------------------------------------------------- main


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn-base", default="postgresql://postgres:postgres@localhost:5432")
    ap.add_argument("--skip-fdw", action="store_true")
    args = ap.parse_args()

    base = args.dsn_base.rstrip("/")
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "plans").mkdir(exist_ok=True)

    with psycopg.connect(f"{base}/postgres", autocommit=True) as admin:
        admin.execute("DROP DATABASE IF EXISTS spike_claims")
        admin.execute("CREATE DATABASE spike_claims")

    tmdb = psycopg.connect(f"{base}/spike_tmdb")
    claims_db = psycopg.connect(f"{base}/spike_claims")
    for c in (tmdb, claims_db):
        c.execute("SET statement_timeout = '120s'")

    print("building local claim/release rows")
    claims, releases = build_local_rows(tmdb)
    print(f"  {len(claims)} claims ({sum(1 for c in claims if c[4] == 'active')} active), {len(releases)} release variants")

    # Option A: local tables as schema "claims" inside the TMDB database.
    load_local(tmdb, "claims", claims, releases)
    tmdb.execute("DROP INDEX IF EXISTS spike_series_genres_by_genre, spike_movie_genres_by_genre, spike_seasons_by_series")
    tmdb.commit()

    # Option B: local tables + projection in the claims database.
    load_local(claims_db, "public", claims, releases)
    claims_db.commit()
    print("refreshing projection (option B)")
    projection = refresh_projection(tmdb, claims_db)
    print(f"  {projection}")

    # Option C: postgres_fdw from the claims database to the TMDB database.
    if not args.skip_fdw:
        claims_db.execute("CREATE EXTENSION IF NOT EXISTS postgres_fdw")
        claims_db.execute(
            "CREATE SERVER tmdb_srv FOREIGN DATA WRAPPER postgres_fdw "
            "OPTIONS (host 'localhost', port '5432', dbname 'spike_tmdb', use_remote_estimate 'true', fetch_size '10000')"
        )
        user, pw = base.split("//")[1].split("@")[0].split(":")
        claims_db.execute(
            f"CREATE USER MAPPING FOR CURRENT_USER SERVER tmdb_srv OPTIONS (user '{user}', password '{pw}')"
        )
        claims_db.execute("CREATE SCHEMA tmdb")
        claims_db.execute(
            "IMPORT FOREIGN SCHEMA public LIMIT TO (movie, movie_genres_assoc, series, series_genres_assoc, series_seasons) "
            "FROM SERVER tmdb_srv INTO tmdb"
        )
        claims_db.commit()

    options: list[tuple[str, psycopg.Connection, callable, dict]] = [
        ("A", tmdb, q_direct, {"cat": "public", "loc": "claims"}),
        ("B", claims_db, q_projection, {}),
    ]
    if not args.skip_fdw:
        options.append(("C", claims_db, q_direct, {"cat": "tmdb", "loc": "public"}))

    results: dict = {"projection_refresh": projection, "queries": {}}

    def run_option(label, conn, builder, fmt):
        for name, kind, genre, variant, offset, year, have in QUERIES:
            sql = builder(kind, genre, variant, offset, year, have)
            if fmt:
                sql = sql.format(**fmt)
            try:
                ms, rows, stats = time_query(conn, sql)
                conn.commit()
            except psycopg.errors.QueryCanceled:
                conn.rollback()
                ms, rows, stats = None, None, {"plan_text": "timed out after 120s"}
            entry = results["queries"].setdefault(name, {})
            entry[label] = {
                "ms": None if ms is None else round(ms, 1),
                "rows": rows if rows is None else [list(r) for r in rows],
                "shared_hit": stats.get("shared_hit"),
                "shared_read": stats.get("shared_read"),
            }
            slug = "".join(ch if ch.isalnum() else "_" for ch in name)[:60]
            (RESULTS / "plans" / f"{label}__{slug}.txt").write_text(sql + "\n\n" + stats["plan_text"], encoding="utf-8")
            print(f"  [{label}] {name}: {entry[label]['ms']} ms")

    for label, conn, builder, fmt in options:
        print(f"option {label}")
        run_option(label, conn, builder, fmt)

    # Option A+: same as A with the indexes TMDB-Service lacks.
    print("option A+ (adding indexes to TMDB-Service tables)")
    tmdb.execute("CREATE INDEX spike_series_genres_by_genre ON series_genres_assoc (genre_id, series_id)")
    tmdb.execute("CREATE INDEX spike_movie_genres_by_genre ON movie_genres_assoc (genre_id, movie_id)")
    tmdb.execute("CREATE INDEX spike_seasons_by_series ON series_seasons (series_id, season_number)")
    tmdb.execute("ANALYZE series_genres_assoc; ANALYZE movie_genres_assoc; ANALYZE series_seasons")
    tmdb.commit()
    run_option("A+", tmdb, q_direct, {"cat": "public", "loc": "claims"})

    # Correctness: every option must return identical rows for every query.
    mismatches = []
    for name, per in results["queries"].items():
        ref = per["B"]["rows"]
        for label, r in per.items():
            if r["rows"] is not None and r["rows"] != ref:
                mismatches.append(f"{name}: {label} differs from B")
    results["mismatches"] = mismatches

    for r in results["queries"].values():
        for v in r.values():
            v["row_count"] = None if v["rows"] is None else len(v["rows"])
            v.pop("rows")
    (RESULTS / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    write_summary(results)
    tmdb.close()
    claims_db.close()
    print("mismatches:", mismatches or "none")


def write_summary(results: dict) -> None:
    labels = ["A", "A+", "B", "C"]
    out = io.StringIO()
    out.write("# Spike results\n\nMedian of 5 warm runs, milliseconds. Page size 50. `—` = timed out (120 s).\n\n")
    out.write("| Query | " + " | ".join(labels) + " |\n|" + " --- |" * (len(labels) + 1) + "\n")
    for name, per in results["queries"].items():
        cells = []
        for lab in labels:
            v = per.get(lab)
            cells.append("n/a" if v is None else ("—" if v["ms"] is None else f"{v['ms']:,.1f}"))
        out.write(f"| {name} | " + " | ".join(cells) + " |\n")
    out.write("\n## Projection refresh (option B)\n\n")
    for k, v in results["projection_refresh"].items():
        out.write(f"- {k}: {v}{'' if k == 'size' else ' s'}\n")
    out.write("\n## Correctness\n\n")
    out.write("All options returned identical rows.\n" if not results["mismatches"] else "\n".join(f"- {m}" for m in results["mismatches"]) + "\n")
    (RESULTS / "summary.md").write_text(out.getvalue(), encoding="utf-8")


if __name__ == "__main__":
    main()
