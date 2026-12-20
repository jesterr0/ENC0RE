"""Suggestions: ranking, readiness, hides and staff removals (from
backend/tests/test_suggestions.py and test_suggestion_removals.py)."""

from datetime import UTC, date, datetime

import pytest

from conftest import answer, eventually, login, make_user, set_setting


@pytest.fixture
def catalog(db):
    """Movies and seasons, ready or not, recent or old, requested or not."""
    ann = make_user(db, "ann")
    boss = make_user(db, "boss", "manager")
    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    movies = [
        # tmdb, title, poster, runtime, votes, popularity, digital (days ago), physical (days ago), genre
        (1, "Recent Hit", "/a.jpg", 120, 5, 50.0, 10, None, 18),
        (2, "Old Classic", "/b.jpg", 100, 500, 80.0, 4000, 3900, 35),
        (3, "Not Out Yet", "/c.jpg", 90, 500, 99.0, -5, None, 18),
        (4, "Few Votes Old", "/d.jpg", 95, 2, 10.0, 1000, None, 18),
        (5, "No Poster", None, 95, 500, 70.0, 20, None, 18),
        (6, "Requested Old", None, 0, 0, 1.0, 2000, None, 35),
        (7, "Released Already", "/g.jpg", 100, 500, 60.0, 30, None, 18),
        (8, "Claimed", "/h.jpg", 100, 500, 60.0, 30, None, 18),
        (9, "Blocked", "/i.jpg", 100, 500, 60.0, 30, None, 18),
        (10, "Physical First", "/j.jpg", 110, 50, 30.0, 40, 50, 35),
        (11, "Removed", "/k.jpg", 110, 50, 30.0, 40, None, 35),
        (12, "Zero Runtime", "/l.jpg", 0, 500, 30.0, 40, None, 35),
    ]
    for tmdb, title, poster, runtime, votes, pop, digital, physical, genre in movies:
        db.execute(
            "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, popularity, poster_path, runtime,"
            " vote_count) VALUES ('movie', %s, %s, make_date(2000 + %s, 1, 1), %s, %s, %s, %s)",
            (tmdb, title, tmdb, pop, poster, runtime, votes),
        )
        db.execute(
            "INSERT INTO catalog_movie_availability (tmdb_id, digital_on, physical_on) VALUES"
            " (%s, current_date - %s::int, current_date - %s::int)",
            (tmdb, digital, physical),
        )
        db.execute("INSERT INTO catalog_title_genre (media_type, genre_id, tmdb_id) VALUES ('movie', %s, %s)",
                   (genre, tmdb))
    series = [
        # tmdb, title, popularity, seasons: (number, ready days ago, finale known)
        (100, "Show A", 40.0, [(1, 400, True), (2, 30, True), (3, 5, False)]),
        (101, "Show B", 90.0, [(1, 20, True), (2, -10, True)]),
        (102, "Show C", 5.0, [(1, 1000, True)]),
    ]
    for tmdb, title, pop, seasons in series:
        db.execute(
            "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, popularity, poster_path, vote_count)"
            " VALUES ('tv', %s, %s, '2010-01-01', %s, '/s.jpg', 100)",
            (tmdb, title, pop),
        )
        for number, ready, finale in seasons:
            db.execute(
                "INSERT INTO catalog_season (series_id, season_number, name, air_date, episode_count)"
                " VALUES (%s, %s, %s, make_date(2010 + %s, 1, 1), 10)",
                (tmdb, number, f"Season {number}", number),
            )
            db.execute(
                "INSERT INTO catalog_season_availability (series_id, season_number, ready_on, finale_known)"
                " VALUES (%s, %s, current_date - %s::int, %s)",
                (tmdb, number, ready, finale),
            )
    rid = db.execute(
        "INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot) VALUES ('movie', 7, 'res=1080p', 'x')"
        " RETURNING id"
    ).fetchone()[0]
    db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, state)"
        " VALUES (%s, 'movie', 8, 'res=1080p', 'x', 'active')",
        (boss,),
    )
    db.execute("INSERT INTO title_block (media_type, tmdb_id, reason) VALUES ('movie', 9, 'no')")
    db.execute(
        "INSERT INTO suggestion_removal_request (tmdb_id, title, reason, decision) VALUES (11, 'Removed', 'r', 'approved')"
    )
    for item, (mt, tmdb, season, variant, reward, at) in enumerate([
        ("movie", 6, None, None, 10, "2026-01-02"),
        ("movie", 6, None, "res=2160p", 25.5, "2026-01-03"),
        ("tv", 102, 1, "res=1080p", None, "2026-01-01"),
        ("movie", 4, None, "res=999p", 5, "2026-01-01"),
    ]):
        db.execute(
            "INSERT INTO tracker_request (source_id, source_item_id, name, requested_at, status, match_status,"
            " media_type, tmdb_id, season_number, variant_key, reward_amount, reward_unit)"
            " VALUES (%s, %s, 'req', %s, 'open', 'matched', %s, %s, %s, %s, %s, 'BP')",
            (source, f"r{item}", at, mt, tmdb, season, variant, reward),
        )
    set_setting(db, "claims.scopes", ["movie", "season"])
    return {"ann": ann, "boss": boss, "release": rid}


def shown(r):
    """Items with dates relative to today, as the data is."""
    if r.status_code != 200:
        return answer(r)
    body = r.json()
    today = datetime.now(UTC).date()  # the core counts days in UTC
    for item in body["items"]:
        if item.get("available_on"):
            item["available_on"] = (date.fromisoformat(item["available_on"]) - today).days
    return [r.status_code, body]


def test_ranked(client, catalog, snapshot):
    login(client, "ann")
    for label, params in {
        "movies": {"media_type": "movie"},
        "page 2": {"media_type": "movie", "page": 2, "page_size": 3},
        "requested only": {"media_type": "movie", "requested_only": "yes"},
        "genre": {"media_type": "movie", "genre": 35},
        "years": {"media_type": "movie", "year_from": 2003, "year_to": 2010},
        "seasons": {"media_type": "tv"},
        "series": {"media_type": "tv", "group": "series", "page_size": 1},
        "series page 2": {"media_type": "tv", "group": "series", "page_size": 1, "page": 2},
        "tv years": {"media_type": "tv", "year_from": 2012},
    }.items():
        snapshot(label, shown(client.get("/api/suggestions", params=params)))


def test_variant_view(client, catalog, snapshot):
    login(client, "ann")
    for label, params in {
        "variant": {"media_type": "movie", "variant": "res=2160p"},
        "has variant": {"media_type": "movie", "variant": "res=2160p", "has_variant": "res=1080p"},
        "only has": {"media_type": "movie", "has_variant": "res=1080p"},
        "unknown": {"media_type": "movie", "variant": "res=999"},
        "same": {"media_type": "movie", "variant": "res=1080p", "has_variant": "res=1080p"},
        "tv variant": {"media_type": "tv", "variant": "res=1080p", "group": "series"},
    }.items():
        snapshot(label, shown(client.get("/api/suggestions", params=params)))


def test_refusals(client, db, catalog, snapshot):
    assert client.get("/api/suggestions", params={"media_type": "movie"}).status_code == 401
    login(client, "ann")
    for label, params in {
        "missing": {},
        "bad media": {"media_type": "book"},
        "several": {"media_type": "x", "genre": "x", "year_from": 1800, "page": 0, "page_size": 500,
                    "group": "all", "requested_only": "maybe"},
        "year to": {"media_type": "movie", "year_to": 2201},
    }.items():
        snapshot(label, answer(client.get("/api/suggestions", params=params)))
    set_setting(db, "claims.scopes", ["season"])
    snapshot("scope", answer(client.get("/api/suggestions", params={"media_type": "movie"})))


def test_hides(client, db, catalog, snapshot):
    login(client, "ann")
    for label, body in {
        "movie": {"media_type": "movie", "tmdb_id": 1},
        "again": {"media_type": "movie", "tmdb_id": 1},
        "movie variant": {"media_type": "movie", "tmdb_id": 2, "variant_key": "res=1080p"},
        "series card": [{"media_type": "tv", "tmdb_id": 100, "season_number": 2},
                        {"media_type": "tv", "tmdb_id": 100, "season_number": 3}],
        "lax": {"media_type": "movie", "tmdb_id": "10", "season_number": None},
    }.items():
        snapshot(label, answer(client.post("/api/suggestions/hide", json=body)))
    snapshot("hidden", answer(client.get("/api/suggestions/hidden")))
    snapshot("ranked without hidden", shown(client.get("/api/suggestions", params={"media_type": "movie"})))
    snapshot("seasons without hidden", shown(client.get("/api/suggestions", params={"media_type": "tv"})))
    for label, body in {
        "bad fields": {"media_type": "x", "tmdb_id": 0},
        "movie with season": {"media_type": "movie", "tmdb_id": 1, "season_number": 2},
        "empty list": [],
        "tv without season": [{"media_type": "tv", "tmdb_id": 1}],
        "number": 5,
        "empty variant": {"media_type": "tv", "tmdb_id": 1, "season_number": 1, "variant_key": ""},
        "list with junk": [{"media_type": "movie", "tmdb_id": 1}, 3],
        "list of empties": [{}, {}],
        "null": None,
        "season too big": {"media_type": "tv", "tmdb_id": 1, "season_number": 10000},
    }.items():
        snapshot(f"refused {label}", answer(client.post("/api/suggestions/hide", json=body)))
    snapshot("unhide", answer(client.post("/api/suggestions/unhide", json=[
        {"media_type": "movie", "tmdb_id": 1}, {"media_type": "tv", "tmdb_id": 100, "season_number": 3}])))
    snapshot("unhide wrong variant", answer(client.post("/api/suggestions/unhide", json={
        "media_type": "movie", "tmdb_id": 2})))
    snapshot("unhide refused", answer(client.post("/api/suggestions/unhide", json={"media_type": "movie"})))
    snapshot("hidden after", answer(client.get("/api/suggestions/hidden")))
    with client.browser(same_address=False) as boss:
        login(boss, "boss")
        snapshot("someone else's", answer(boss.get("/api/suggestions/hidden")))


def test_hide_quota(client, db, catalog, snapshot):
    db.execute(
        "INSERT INTO hidden_suggestion (user_id, media_type, tmdb_id, variant_key)"
        " SELECT %s, 'movie', 100000 + n, '' FROM generate_series(1, 9999) n",
        (catalog["ann"],),
    )
    login(client, "ann")
    snapshot("last one", answer(client.post("/api/suggestions/hide", json={"media_type": "movie", "tmdb_id": 1})))
    snapshot("over", answer(client.post("/api/suggestions/hide", json={"media_type": "movie", "tmdb_id": 2})))
    snapshot("replay", answer(client.post("/api/suggestions/hide", json={"media_type": "movie", "tmdb_id": 1})))
    snapshot("count", db.execute("SELECT count(*) FROM hidden_suggestion").fetchone()[0])


def test_removals(client, db, catalog, snapshot):
    login(client, "ann")
    for label, body in {
        "request": {"tmdb_id": 2, "reason": "  Not a fit  "},
        "again": {"tmdb_id": 2, "reason": "x"},
        "removed already": {"tmdb_id": 11, "reason": "x"},
        "unknown": {"tmdb_id": 999, "reason": "x"},
        "blank reason": {"tmdb_id": 3, "reason": " \x1c "},
        "long reason": {"tmdb_id": 3, "reason": "x" * 501},
        "bad": {"tmdb_id": 0},
        "huge id": {"tmdb_id": 2**62, "reason": "x"},
    }.items():
        snapshot(label, answer(client.post("/api/suggestions/removals", json=body)))
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id) VALUES ('movie', 50)")
    snapshot("untitled", answer(client.post("/api/suggestions/removals", json={"tmdb_id": 50, "reason": "x"})))
    snapshot("member list", answer(client.get("/api/suggestions/removals")))

    with client.browser(same_address=False) as boss:
        login(boss, "boss")
        snapshot("pending", answer(boss.get("/api/suggestions/removals")))
        ids = dict(db.execute("SELECT tmdb_id, id FROM suggestion_removal_request").fetchall())
        snapshot("approve", answer(boss.put(f"/api/suggestions/removals/{ids[2]}/decision", json={"decision": "approved"})))
        snapshot("approve again", answer(boss.put(f"/api/suggestions/removals/{ids[2]}/decision",
                                                  json={"decision": "dismissed"})))
        snapshot("dismiss", answer(boss.put(f"/api/suggestions/removals/{ids[50]}/decision",
                                            json={"decision": "dismissed"})))
        snapshot("bad decision", answer(boss.put(f"/api/suggestions/removals/{ids[50]}/decision",
                                                 json={"decision": "maybe"})))
        snapshot("removed", answer(boss.get("/api/suggestions/removals", params={"view": "removed"})))
        snapshot("bad view", answer(boss.get("/api/suggestions/removals", params={"view": "x", "page_size": 0})))
        snapshot("ranked without removed", [i["tmdb_id"] for i in shown(
            boss.get("/api/suggestions", params={"media_type": "movie"}))[1]["items"]])
        snapshot("restore", answer(boss.put(f"/api/suggestions/removals/{ids[11]}/restore")))
        snapshot("restore again", answer(boss.put(f"/api/suggestions/removals/{ids[11]}/restore")))
        snapshot("restore pending", answer(boss.put(f"/api/suggestions/removals/{ids[50]}/restore")))
        snapshot("restore missing", answer(boss.put("/api/suggestions/removals/999999/restore")))
        assert eventually(lambda: db.execute(
            "SELECT count(*) FROM inbox_notice").fetchone()[0] == 2)
        snapshot("notices", db.execute(
            "SELECT kind, title, message FROM inbox_notice ORDER BY id").fetchall())
        snapshot("ranked after restore", [i["tmdb_id"] for i in shown(
            boss.get("/api/suggestions", params={"media_type": "movie"}))[1]["items"]])
