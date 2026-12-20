"""Browse and title search (from backend/tests/test_browse.py, test_search.py).

A deterministic random catalog with claims, releases, blocks, withdrawn
sightings, tracker requests and unlisted seasons is paged through; every page
is compared with the Python core's (see the `snapshot` fixture)."""

import random

import pytest

from conftest import login, make_user

VARIANTS = ("res=1080p", "res=2160p")


def set_scopes(db, value):
    db.execute(
        "INSERT INTO instance_setting (key, value) VALUES ('claims.scopes', %s::jsonb)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (value,),
    )


@pytest.fixture
def dataset(db):
    rng = random.Random(20261201)
    alice = make_user(db, "alice")
    bob = make_user(db, "bob")
    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    listed = set()
    for media_type, count in (("movie", 60), ("tv", 25)):
        for tmdb_id in range(1, count + 1):
            pop = rng.choice([None, 1.0, 1.0, 2.5, 7.0, rng.uniform(0, 100)])
            year = rng.choice([None, *range(1990, 2021)])
            db.execute(
                "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, popularity, poster_path)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                (media_type, tmdb_id, f"{media_type} {tmdb_id}",
                 f"{year}-06-01" if year else None, pop, f"/p{tmdb_id}.jpg" if rng.random() < 0.5 else None),
            )
            for g in (18, 35):
                if rng.random() < 0.5:
                    db.execute(
                        "INSERT INTO catalog_title_genre (media_type, genre_id, tmdb_id) VALUES (%s, %s, %s)",
                        (media_type, g, tmdb_id),
                    )
            if media_type == "tv":
                first = 0 if rng.random() < 0.3 else 1
                for n in range(first, rng.randint(1, 4) + 1):
                    aired = rng.choice([None, *range(1990, 2021)])
                    db.execute(
                        "INSERT INTO catalog_season (series_id, season_number, name, air_date, episode_count)"
                        " VALUES (%s, %s, %s, %s, %s)",
                        (tmdb_id, n, f"S{n}", f"{aired}-03-01" if aired else None, rng.choice([None, 8, 10])),
                    )
                    listed.add((tmdb_id, n))
    units = [("movie", t, None) for t in range(1, 61)] + [("tv", t, n) for t, n in sorted(listed)]
    for tid in range(1, 26):
        if rng.random() < 0.3:
            last = max(n for (t, n) in listed if t == tid)
            units.append(("tv", tid, last + rng.randint(1, 2)))
    taken = set()
    for mt, tid, sn in units:
        for v in VARIANTS:
            roll = rng.random()
            if roll < 0.2:
                rid = db.execute(
                    "INSERT INTO release (media_type, tmdb_id, season_number, variant_key, title_snapshot)"
                    " VALUES (%s, %s, %s, %s, 'x') RETURNING id",
                    (mt, tid, sn, v),
                ).fetchone()[0]
                if rng.random() < 0.3:
                    # Withdrawn everywhere: the release no longer counts.
                    db.execute(
                        "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at, release_id,"
                        " withdrawn_at, match_status) VALUES (%s, %s, 'x', now(), %s, now(), 'matched')",
                        (source, f"s{rid}", rid),
                    )
            elif roll < 0.35 and (mt, tid, sn, v) not in taken:
                taken.add((mt, tid, sn, v))
                db.execute(
                    "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key,"
                    " title_snapshot, state) VALUES (%s, %s, %s, %s, %s, 'x', 'active')",
                    (rng.choice([alice, bob]), mt, tid, sn, v),
                )
            elif roll < 0.4:
                db.execute(
                    "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key,"
                    " title_snapshot, state) VALUES (%s, %s, %s, %s, %s, 'x', 'canceled')",
                    (alice, mt, tid, sn, v),
                )
            if rng.random() < 0.12:
                db.execute(
                    "INSERT INTO tracker_request (source_id, source_item_id, name, requested_at, status,"
                    " reward_amount, reward_unit, media_type, tmdb_id, season_number, variant_key)"
                    " VALUES (%s, %s, 'req', now() - interval '1 day' * %s, 'open', %s, %s, %s, %s, %s, %s)",
                    (source, f"r{mt}{tid}{sn}{v}", rng.randint(1, 9),
                     rng.choice([None, 10, 25.5]), rng.choice([None, "BP"]), mt, tid, sn,
                     rng.choice([None, v])),
                )
        if rng.random() < 0.06:
            db.execute(
                "INSERT INTO title_block (media_type, tmdb_id, season_number, reason) VALUES (%s, %s, %s, %s)",
                (mt, tid, sn if rng.random() < 0.5 else None, f"blocked {tid}"),
            )
    set_scopes(db, '[\"movie\", \"season\"]')
    return alice


def all_pages(client, params):
    pages = []
    for page in range(1, 50):
        r = client.get("/api/browse", params={**params, "page": page})
        assert r.status_code == 200, r.text
        pages.append(r.json())
        if not r.json()["has_more"]:
            break
    return pages


QUERIES = [
    {"media_type": "movie", "variant": "res=1080p", "page_size": 7},
    {"media_type": "movie", "variant": "res=2160p", "availability": "all", "page_size": 13},
    {"media_type": "movie", "variant": "res=1080p", "genre": 18, "year_from": 2000, "year_to": 2010},
    {"media_type": "movie", "variant": "res=2160p", "requested_only": "true", "availability": "all"},
    {"media_type": "tv", "variant": "res=1080p", "page_size": 9},
    {"media_type": "tv", "variant": "res=2160p", "availability": "all", "include_specials": "true", "page_size": 11},
    {"media_type": "tv", "variant": "res=1080p", "group": "series", "page_size": 4},
    {"media_type": "tv", "variant": "res=2160p", "group": "series", "availability": "all", "page_size": 5},
    {"media_type": "tv", "variant": "res=1080p", "year_from": 2005, "genre": 35, "include_specials": "true"},
    {"media_type": "tv", "variant": "res=1080p", "requested_only": "true", "group": "series"},
]


def test_browse_pages(client, db, dataset, snapshot):
    login(client, "alice")
    for i, params in enumerate(QUERIES):
        snapshot(f"query {i}", all_pages(client, params))
    # Past the end: no total.
    snapshot("past the end", client.get("/api/browse", params={**QUERIES[0], "page": 500}).json())


def test_browse_refusals(client, db, dataset, snapshot):
    login(client, "alice")
    base = {"media_type": "movie", "variant": "res=1080p"}
    for label, params in {
        "unknown variant": {**base, "variant": "res=720p"},
        "bad media type": {**base, "media_type": "person"},
        "bad availability": {**base, "availability": "some"},
        "page size": {**base, "page_size": 101},
        "page zero": {**base, "page": 0},
        "year": {**base, "year_from": 1500},
        "bad group": {**base, "group": "x"},
        "missing variant": {"media_type": "movie"},
    }.items():
        r = client.get("/api/browse", params=params)
        assert r.status_code == 422, label
        detail = r.json()["detail"]
        snapshot(label, detail if isinstance(detail, str) else [[e["type"], e["loc"]] for e in detail])
    set_scopes(db, '[\"season\"]')
    r = client.get("/api/browse", params=base)
    assert r.json() == {"detail": "This group does not claim movies."}
    assert client.get("/api/browse", params={**base, "media_type": "tv"}).status_code == 200


TITLES = [
    ("tv", 1420, "New Girl", "New Girl", "2011-09-20", 1500.0, "tt1826940"),
    ("movie", 9001, "New Girl", "New Girl", "1969-04-07", 0.4, None),
    ("movie", 9002, "New Girls 24 Hours", None, "2015-09-01", 0.3, None),
    ("movie", 557, "Spider-Man", "Spider-Man", "2002-05-01", 30.0, "tt0145487"),
    ("movie", 634649, "Spider-Man: No Way Home", None, "2021-12-15", 47.0, None),
    ("movie", 194, "Amélie", "Le Fabuleux Destin d'Amélie Poulain", "2001-04-25", 18.0, None),
    ("movie", 13804, "Fast & Furious", None, "2009-04-02", 1.1, None),
    ("movie", 346364, "It", "It", "2017-09-06", 14.6, None),
    ("movie", 9100, "Itchy Feet", None, "1990-01-01", 90.0, None),
    ("tv", 1429, "Attack on Titan", "進撃の巨人", "2013-04-07", 120.0, None),
    ("movie", 438631, "Dune", "Dune", "2021-09-15", 60.0, None),
    ("movie", 841, "Dune", "Dune", "1984-12-14", 20.0, None),
    ("movie", 693134, "Dune: Part Two", None, "2024-02-27", 80.0, None),
    ("tv", 9200, "The Wire", None, "2002-06-02", 1400.0, None),
    ("movie", 9201, "The", None, "2021-01-16", 0.2, None),
    ("movie", 9300, "Overlord", None, "2018-11-01", 51.0, None),
    ("tv", 9301, "Lord of Mysteries", None, "2025-06-28", 17.0, None),
    ("movie", 78, "Blade Runner 2049", None, "2017-10-04", 5.0, None),
]


@pytest.fixture
def catalog(db):
    for row in TITLES:
        db.execute(
            "INSERT INTO catalog_title (media_type, tmdb_id, title, original_title, release_date,"
            " popularity, imdb_id) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            row,
        )
    db.execute(
        "INSERT INTO catalog_season (series_id, season_number, name)"
        " VALUES (1420, 0, 'Specials'), (1420, 1, 'S1'), (1420, 2, 'S2')"
    )
    set_scopes(db, '[\"movie\", \"season\"]')


SEARCHES = [
    "spider man", "SPIDERMAN", "spider-man", "Spider–Man", "amelie", "fast and furious",
    "fabuleux destin", "進撃の巨人", "the", "new girl", "lord", "it", "ne", "new girl 2011",
    "Dune (1984)", "dune", "blade runner 2049", "https://www.themoviedb.org/tv/1420-new-girl",
    "tv/1420", "movie/1420", "tmdb:1420", "https://www.imdb.com/title/tt1826940/", "tt1826940",
    "   ", "!!!", "x",
]


def test_search(client, db, catalog, snapshot):
    make_user(db, "ann")
    login(client, "ann")
    for q in SEARCHES:
        r = client.get("/api/search", params={"q": q})
        assert r.status_code == 200, (q, r.text)
        snapshot(q, r.json())
    snapshot("limit", client.get("/api/search", params={"q": "dune", "limit": 2}).json())
    assert client.get("/api/search", params={"q": "x", "limit": 51}).status_code == 422
    assert client.get("/api/search", params={"q": "x" * 201}).status_code == 422
    assert client.get("/api/search").status_code == 422


def test_search_state_releases_and_scopes(client, db, catalog, snapshot):
    ann = make_user(db, "ann")
    login(client, "ann")
    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, state)"
        " VALUES (%s, 'tv', 1420, 1, 'res=1080p', 'x', 'active'), (%s, 'tv', 1420, 2, 'res=1080p', 'x', 'completed')",
        (ann, ann),
    )
    db.execute("INSERT INTO title_block (media_type, tmdb_id, reason) VALUES ('movie', 438631, 'no')")
    for n, (season, key, withdrawn) in enumerate(
        [(1, "res=2160p", False), (2, "res=1080p", True), (2, "res=720p", False), (1, "res=1080p", False)]
    ):
        rid = db.execute(
            "INSERT INTO release (media_type, tmdb_id, season_number, variant_key, title_snapshot, name,"
            " published_at) VALUES ('tv', 1420, %s, %s, 'x', %s, now() - interval '1 hour' * %s) RETURNING id",
            (season, key, f"New.Girl.S0{season}-{n}", n),
        ).fetchone()[0]
        db.execute(
            "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at, release_id, url,"
            " withdrawn_at, match_status) VALUES (%s, %s, 'x', now(), %s, %s, %s, 'matched')",
            (source, f"s{n}", rid, f"https://t/{n}", "2026-01-01" if withdrawn else None),
        )
    r = client.get("/api/search", params={"q": "new girl", "with_releases": "true"})
    snapshot("with releases", r.json())
    snapshot("without", client.get("/api/search", params={"q": "dune"}).json())
    set_scopes(db, '[\"season\"]')
    assert {h["media_type"] for h in client.get("/api/search", params={"q": "new girl"}).json()} == {"tv"}


def test_browse_and_search_need_a_session(client):
    assert client.get("/api/search", params={"q": "dune"}).status_code == 401
    assert client.get("/api/browse", params={"media_type": "movie", "variant": "res=1080p"}).status_code == 401
