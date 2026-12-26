"""Claims: create, rules, races, edit, cancel, delete, renew, extend,
completion requests, history, claim detail and the title page (from
backend/tests/test_claims.py, test_claim_edit.py, test_claim_events.py,
test_claim_notices.py, test_history.py).

Outbox events, inbox notices, claim events and activity entries are read from
the database and compared with the Python core's through snapshots."""

import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import eventually, login, make_user, set_setting

MOVIE = {"media_type": "movie", "tmdb_id": 100, "variant_key": "res=1080p"}
SEASON = {"media_type": "tv", "tmdb_id": 100, "season_number": 2, "variant_key": "res=1080p"}
QUALIFIED = {
    "attributes": [{
        "key": "res", "label": "Resolution",
        "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}],
    }],
    "variants": [{"res": "1080p"}, {"res": "2160p"}],
    "qualifiers": [{"key": "cut", "label": "Cut", "values": [
        {"key": "directors", "label": "Director's Cut"}, {"key": "extended", "label": "Extended"},
    ]}],
}


@pytest.fixture
def catalog(db):
    # Movie 100 and series 100 share a TMDb ID on purpose.
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, poster_path) VALUES"
        " ('movie', 100, 'The Movie', '1999-03-31', '/m.jpg'), ('tv', 100, 'The Show', NULL, NULL)"
    )
    db.execute(
        "INSERT INTO catalog_season (series_id, season_number, name) VALUES"
        " (100, 1, 'Season 1'), (100, 2, 'Season 2')"
    )
    for i in range(6):
        db.execute(
            "INSERT INTO catalog_title (media_type, tmdb_id, title) VALUES ('movie', %s, %s)",
            (200 + i, f"Filler {i}"),
        )


def as_member(client, db, name="ann", role="member"):
    make_user(db, name, role=role)
    login(client, name)


def claim(client, body, **extra):
    return client.post("/api/claims", json={**body, **extra})


WHEN = re.compile(r"\d{4}-\d\d-\d\d \d\d:\d\d UTC")


def side_effects(db):
    """Everything a claim change writes besides the claim, run-independent."""
    def rows(sql):
        cur = db.execute(sql)
        names = [c.name for c in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    def eq(row):
        return json.loads(json.dumps(row, default=str))

    events = [eq(r["payload"]) for r in rows("SELECT payload FROM outbox_event ORDER BY created_at, payload->>'type', payload->'claim'->>'id'")]
    notices = [
        {**r, "message": WHEN.sub("<when>", r["message"])}
        for r in rows("SELECT a.username AS recipient, n.kind, n.title, n.message FROM inbox_notice n"
                      " JOIN app_user a ON a.id = n.recipient_id ORDER BY n.id")
    ]
    history = rows(
        "SELECT c.title_snapshot AS claim, e.kind, a.username AS actor, e.reason, e.expires_at IS NOT NULL AS expires"
        " FROM claim_event e JOIN claim c ON c.id = e.claim_id LEFT JOIN app_user a ON a.id = e.actor_id"
        " ORDER BY e.id"
    )
    activity = [eq(r) for r in rows(
        "SELECT actor_name, action, target_type, target_label, details FROM activity_entry ORDER BY id"
    )]
    return {"events": events, "notices": notices, "history": history, "activity": activity}


def wait_for_rows(db, table, count):
    assert eventually(lambda: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] >= count)


# ---------------------------------------------------------------- create


def test_claim_movie_and_season_independently(client, db, catalog, snapshot):
    as_member(client, db)
    m = claim(client, MOVIE)
    assert m.status_code == 201, m.text
    snapshot("movie", m.json())
    s = claim(client, SEASON)
    assert s.status_code == 201
    snapshot("season", s.json())
    assert claim(client, MOVIE, variant_key="res=2160p").status_code == 201
    snapshot("mine", client.get("/api/me/claims").json())
    wait_for_rows(db, "outbox_event", 3)
    snapshot("side effects", side_effects(db))


def test_second_claim_on_same_work_returns_owner(client, db, catalog, snapshot):
    as_member(client, db)
    assert claim(client, MOVIE).status_code == 201
    with client.browser() as bob:
        as_member(bob, db, "bob")
        r = claim(bob, MOVIE)
        assert r.status_code == 409
        snapshot("taken", r.json())
        snapshot("check", bob.get("/api/claims/check", params=MOVIE).json())


def test_concurrent_claims_yield_one_owner(client, db, catalog):
    names = [f"racer{i}" for i in range(6)]
    browsers = []
    for n in names:
        make_user(db, n)
        b = client.browser()
        login(b, n)
        browsers.append((n, b))

    def attempt(item):
        name, b = item
        r = b.post("/api/claims", json=SEASON)
        return r.status_code, (r.json()["detail"].get("owner") if r.status_code == 409 else name)

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(attempt, browsers))
    assert sorted(code for code, _ in results) == [201, 409, 409, 409, 409, 409]
    winner = next(who for code, who in results if code == 201)
    assert {who for _, who in results} == {winner}


def test_limit_holds_under_parallel_requests(client, db, catalog):
    set_setting(db, "claims.active_limit", 2)
    as_member(client, db, "greedy")

    def attempt(i):
        body = {"media_type": "movie", "tmdb_id": 200 + i, "variant_key": "res=1080p"}
        return client.post("/api/claims", json=body).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))
    assert sorted(codes) == [201, 201, 409, 409, 409, 409]


def test_limit(client, db, catalog, snapshot):
    set_setting(db, "claims.active_limit", 1)
    as_member(client, db)
    assert claim(client, MOVIE).status_code == 201
    r = claim(client, SEASON)
    assert r.status_code == 409
    snapshot("limit", r.json())
    snapshot("check", client.get("/api/claims/check", params=SEASON).json())


def test_existing_release_warns_then_blocks(client, db, catalog, snapshot):
    db.execute("INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot) VALUES ('movie', 100, 'res=1080p', 'x')")
    as_member(client, db)
    snapshot("check", client.get("/api/claims/check", params=MOVIE).json())
    r = claim(client, MOVIE)
    assert r.status_code == 409
    snapshot("confirm", r.json())
    assert claim(client, MOVIE, confirm=True).status_code == 201
    set_setting(db, "claims.existing_release_rule", "block")
    db.execute(
        "INSERT INTO release (media_type, tmdb_id, season_number, variant_key, title_snapshot)"
        " VALUES ('tv', 100, 2, 'res=1080p', 'y')"
    )
    snapshot("blocked check", client.get("/api/claims/check", params=SEASON).json())
    r = claim(client, SEASON, confirm=True)
    assert r.status_code == 409
    snapshot("blocked", r.json())
    assert claim(client, SEASON, variant_key="res=2160p").status_code == 201


@pytest.mark.parametrize(
    "body",
    [
        {**MOVIE, "variant_key": "res=720p"},
        {**MOVIE, "tmdb_id": 999},
        {**SEASON, "tmdb_id": 999},
        {**SEASON, "season_number": 9},
        {**MOVIE, "season_number": 1},
        {**SEASON, "season_number": None},
        {**SEASON, "season_number": -1},
        {**SEASON, "season_number": 10000},
        {**MOVIE, "media_type": "person"},
        {**MOVIE, "tmdb_id": 0},
        {**MOVIE, "variant_key": ""},
        {**MOVIE, "variant_key": "garbage"},
        {**MOVIE, "notes": "x" * 1001},
        {**MOVIE, "qualifiers": {"res": "2160p"}},
    ],
    ids=lambda b: json.dumps(b, sort_keys=True)[:80],
)
def test_invalid_work_is_rejected(client, db, catalog, snapshot, body):
    as_member(client, db)
    r = claim(client, body)
    detail = r.json()["detail"]
    snapshot("refusal", [r.status_code, detail if isinstance(detail, (str, dict)) else [[e["type"], e["loc"]] for e in detail]])


def test_check_refusals(client, db, catalog, snapshot):
    as_member(client, db)
    for label, params in {
        "missing": {},
        "bad media type": {**MOVIE, "media_type": "x"},
        "bad id": {**MOVIE, "tmdb_id": "abc"},
        "season range": {**SEASON, "season_number": 10000},
        "unknown variant": {**MOVIE, "variant_key": "res=720p"},
    }.items():
        r = client.get("/api/claims/check", params=params)
        detail = r.json()["detail"]
        snapshot(label, [r.status_code, detail if isinstance(detail, (str, dict)) else [[e["type"], e["loc"]] for e in detail]])


def test_unlisted_season_needs_confirmation(client, db, catalog, snapshot):
    as_member(client, db)
    unlisted = {**SEASON, "season_number": 5}
    snapshot("check", client.get("/api/claims/check", params=unlisted).json())
    snapshot("listed check", client.get("/api/claims/check", params=SEASON).json())
    r = claim(client, unlisted)
    assert r.status_code == 409
    snapshot("refused", r.json())
    assert claim(client, unlisted, confirm=True).json()["detail"]["code"] == "season_not_listed"
    r = claim(client, unlisted, confirm_unlisted=True)
    assert r.status_code == 201 and r.json()["season_number"] == 5
    with client.browser() as bob:
        as_member(bob, db, "bob")
        r = claim(bob, unlisted, confirm_unlisted=True)
        assert r.status_code == 409 and r.json()["detail"]["code"] == "taken"
        assert claim(bob, SEASON, confirm_unlisted=True).status_code == 201
    h = client.get("/api/titles/tv/100/history").json()
    snapshot("seasons", h["seasons"])


def test_scopes_blocks_and_requests_on_the_form(client, db, catalog, snapshot):
    as_member(client, db)
    set_setting(db, "claims.scopes", ["season"])
    r = claim(client, MOVIE)
    assert r.status_code == 422
    snapshot("scope", r.json())
    set_setting(db, "claims.scopes", ["movie", "season"])
    db.execute("INSERT INTO title_block (media_type, tmdb_id, season_number, reason) VALUES ('tv', 100, 2, 'Season 2 is done elsewhere')")
    snapshot("blocked check", client.get("/api/claims/check", params=SEASON).json())
    snapshot("blocked", claim(client, SEASON).json())
    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    for i, (amount, key) in enumerate([(10, None), (25.5, "res=1080p"), (None, "res=2160p")]):
        db.execute(
            "INSERT INTO tracker_request (source_id, source_item_id, name, url, requested_at, status,"
            " reward_amount, reward_unit, media_type, tmdb_id, variant_key, match_status)"
            " VALUES (%s, %s, 'req', %s, now(), 'open', %s, 'BP', 'movie', 100, %s, 'matched')",
            (source, f"r{i}", f"https://t/{i}", amount, key),
        )
    snapshot("requested check", client.get("/api/claims/check", params=MOVIE).json())
    snapshot("title requests", client.get("/api/titles/movie/100/history").json()["requests"])


def test_claim_with_qualifiers(client, db, catalog, snapshot):
    db.execute("INSERT INTO variant_profile (version, definition) VALUES (2, %s::jsonb)", (json.dumps(QUALIFIED),))
    as_member(client, db)
    snapshot("check", client.get("/api/claims/check", params=[*MOVIE.items(), ("qualifier", "cut=directors")]).json())
    snapshot("bad qualifier", client.get("/api/claims/check", params=[*MOVIE.items(), ("qualifier", "cut=fan")]).json())
    r = claim(client, MOVIE, qualifiers={"cut": "directors"})
    assert r.status_code == 201, r.text
    snapshot("made", r.json())
    snapshot("empty qualifier", claim(client, MOVIE, qualifiers={"cut": None}).json())
    snapshot("unknown", claim(client, MOVIE, qualifiers={"cut": "fan"}).json())


# ---------------------------------------------------------------- cancel, delete, edit


def test_owner_cancels_and_work_frees_up(client, db, catalog, snapshot):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    r = client.post(f"/api/claims/{cid}/cancel", json={})
    assert r.status_code == 200
    snapshot("canceled", r.json())
    assert client.get("/api/me/claims").json() == []
    assert claim(client, MOVIE).status_code == 201
    r = client.post(f"/api/claims/{cid}/cancel", json={})
    assert r.status_code == 409
    snapshot("again", r.json())
    wait_for_rows(db, "outbox_event", 3)
    snapshot("side effects", side_effects(db))


def test_cancel_permissions(client, db, catalog, snapshot):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    with client.browser() as bob:
        as_member(bob, db, "bob")
        snapshot("not yours", bob.post(f"/api/claims/{cid}/cancel", json={"reason": "mine now"}).json())
    with client.browser() as boss:
        as_member(boss, db, "boss", role="manager")
        snapshot("no reason", boss.post(f"/api/claims/{cid}/cancel", json={}).json())
        r = boss.post(f"/api/claims/{cid}/cancel", json={"reason": "  Inactive for months  "})
        assert r.status_code == 200
        snapshot("manager", r.json())
        snapshot("missing", boss.post("/api/claims/9999/cancel", json={}).json())
        assert boss.post(f"/api/claims/{cid}/cancel", json={"reason": "x" * 501}).status_code == 422
    wait_for_rows(db, "activity_entry", 1)
    snapshot("side effects", side_effects(db))


def test_public_label(client, db, catalog):
    as_member(client, db)
    made = claim(client, SEASON, public_label="  REPACK \n 2 ").json()
    assert made["public_label"] == "REPACK 2"
    url = f"/api/claims/{made['id']}"
    assert client.patch(url, json={"notes": "n"}).json()["public_label"] == "REPACK 2"
    assert client.patch(url, json={"public_label": "x" * 41}).status_code == 422
    assert claim(client, MOVIE, public_label="x" * 41).status_code == 422
    assert client.patch(url, json={"public_label": "   "}).json()["public_label"] is None
    assert client.patch(url, json={"public_label": "PROPER"}).json()["public_label"] == "PROPER"
    event = db.execute("SELECT payload FROM outbox_event WHERE type = 'claim.created'").fetchone()[0]
    assert event["claim"]["public_label"] == "REPACK 2"
    with client.browser() as bob:
        as_member(bob, db, "bob")
        assert bob.get(url).json()["public_label"] == "PROPER"
        assert bob.patch(url, json={"public_label": "x"}).status_code == 403
        assert claim(bob, SEASON, public_label="PROPER2").status_code == 409  # same work, label or not
    assert db.execute("SELECT count(*) FROM activity_entry").fetchone()[0] == 0
    with client.browser() as boss:
        as_member(boss, db, "boss", role="manager")
        assert boss.patch(url, json={"public_label": None}).json()["public_label"] is None
    wait_for_rows(db, "activity_entry", 1)
    details = db.execute("SELECT details FROM activity_entry").fetchone()[0]
    assert details["change"] == "public label “PROPER” → none"
    # The history every member reads doesn't keep the removed label.
    assert "PROPER" not in client.get(url).text


def test_edit(client, db, catalog, snapshot):
    db.execute("INSERT INTO variant_profile (version, definition) VALUES (2, %s::jsonb)", (json.dumps(QUALIFIED),))
    as_member(client, db)
    cid = claim(client, SEASON, notes="  private  ").json()["id"]
    r = client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p", "qualifiers": {"cut": "extended"}})
    assert r.status_code == 200, r.text
    snapshot("variant", r.json())
    snapshot("season", client.patch(f"/api/claims/{cid}", json={"season_number": 1}).json())
    snapshot("unlisted", client.patch(f"/api/claims/{cid}", json={"season_number": 6}).json())
    snapshot("unlisted ok", client.patch(f"/api/claims/{cid}", json={"season_number": 6, "confirm_unlisted": True}).json())
    snapshot("notes cleared", client.patch(f"/api/claims/{cid}", json={"notes": None}).json())
    snapshot("notes", client.patch(f"/api/claims/{cid}", json={"notes": "new"}).json())
    snapshot("no change", client.patch(f"/api/claims/{cid}", json={}).json())
    with client.browser() as bob:
        as_member(bob, db, "bob")
        bid = claim(bob, SEASON).json()["id"]
        snapshot("not yours", bob.patch(f"/api/claims/{cid}", json={"season_number": 1}).json())
        snapshot("someone else's work", client.patch(f"/api/claims/{cid}", json={"season_number": 2, "variant_key": "res=1080p", "qualifiers": {}}).json())
        snapshot("bob sees", bob.get(f"/api/claims/{cid}").json())
    with client.browser() as boss:
        as_member(boss, db, "boss", role="manager")
        snapshot("manager notes", boss.patch(f"/api/claims/{bid}", json={"notes": "x"}).json())
        snapshot("manager edit", boss.patch(f"/api/claims/{bid}", json={"variant_key": "res=2160p"}).json())
    set_setting(db, "claims.active_limit", 1)
    snapshot("at the limit", client.patch(f"/api/claims/{cid}", json={"qualifiers": {}, "variant_key": "res=1080p"}).json())
    wait_for_rows(db, "activity_entry", 1)
    snapshot("side effects", side_effects(db))


def test_delete(client, db, catalog, snapshot):
    as_member(client, db)
    own = claim(client, MOVIE).json()["id"]
    assert client.delete(f"/api/claims/{own}").status_code == 204
    cid = claim(client, MOVIE).json()["id"]
    done = claim(client, SEASON).json()["id"]
    db.execute("UPDATE claim SET state = 'completed', completion_mode = 'manual', closed_at = now() WHERE id = %s", (done,))
    snapshot("own completed", client.delete(f"/api/claims/{done}").json())
    with client.browser() as boss:
        as_member(boss, db, "boss", role="manager")
        snapshot("manager completed", boss.delete(f"/api/claims/{done}").json())
        assert boss.delete(f"/api/claims/{cid}").status_code == 204
        snapshot("missing", boss.delete("/api/claims/9999").json())
    with client.browser() as root:
        as_member(root, db, "root", role="admin")
        assert root.delete(f"/api/claims/{done}").status_code == 204
    wait_for_rows(db, "activity_entry", 2)
    snapshot("side effects", side_effects(db))


# ---------------------------------------------------------------- lifetime


def test_renew_extend_and_completion_requests(client, db, catalog, snapshot):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    snapshot("no lifetime", client.post(f"/api/claims/{cid}/renew").json())
    set_setting(db, "claims.lifetime_days", 30)
    set_setting(db, "claims.reminder_days", 40)
    cid2 = claim(client, SEASON).json()["id"]
    r = client.post(f"/api/claims/{cid2}/renew")
    assert r.status_code == 200
    snapshot("renewed", r.json())
    snapshot("member extends", client.post(f"/api/claims/{cid2}/extend", json={"days": 5, "reason": "x"}).json())
    with client.browser() as boss:
        as_member(boss, db, "boss", role="manager")
        snapshot("not owner renew", boss.post(f"/api/claims/{cid2}/renew").json())
        snapshot("no expiry", boss.post(f"/api/claims/{cid}/extend", json={"days": 5, "reason": "Busy"}).json())
        snapshot("blank reason", boss.post(f"/api/claims/{cid2}/extend", json={"days": 5, "reason": "  "}).json())
        r = boss.post(f"/api/claims/{cid2}/extend", json={"days": 400, "reason": "x"})
        assert r.status_code == 422
        r = boss.post(f"/api/claims/{cid2}/extend", json={"days": 7, "reason": "Holiday"})
        assert r.status_code == 200
        snapshot("extended", r.json())
        snapshot("active", boss.get("/api/claims/active").json())
    assert client.get("/api/claims/active").status_code == 403
    r = client.post(f"/api/claims/{cid2}/completion-request", json={"reason": " Released it ", "release_url": "https://example.com"})
    assert r.status_code == 204
    snapshot("pending", client.post(f"/api/claims/{cid2}/completion-request", json={"reason": "again"}).json())
    snapshot("blank", client.post(f"/api/claims/{cid}/completion-request", json={"reason": "   "}).json())
    snapshot("bad url", client.post(f"/api/claims/{cid}/completion-request", json={"reason": "x", "release_url": "ftp://x"}).status_code)
    snapshot("mine", client.get("/api/me/claims").json())
    assert eventually(lambda: db.execute("SELECT completion_request_url FROM claim WHERE id = %s", (cid2,)).fetchone()[0] is not None)
    snapshot("stored url", list(db.execute("SELECT completion_request_reason, completion_request_url FROM claim WHERE id = %s", (cid2,)).fetchone()))
    wait_for_rows(db, "activity_entry", 1)
    snapshot("side effects", side_effects(db))


# ---------------------------------------------------------------- history


def test_history_and_detail(client, db, catalog, snapshot):
    as_member(client, db)
    ids = []
    for body in (MOVIE, SEASON, {**SEASON, "season_number": 1}, {"media_type": "movie", "tmdb_id": 201, "variant_key": "res=1080p"}):
        ids.append(claim(client, body).json()["id"])
    client.post(f"/api/claims/{ids[0]}/cancel", json={})
    with client.browser() as bob:
        as_member(bob, db, "bob")
        claim(bob, {"media_type": "movie", "tmdb_id": 202, "variant_key": "res=1080p"})
        for label, params in {
            "own": {},
            "everyone": {"everyone": "true"},
            "member": {"member": "ANN"},
            "state": {"everyone": "true", "state": "canceled"},
            "type": {"everyone": "true", "media_type": "tv"},
            "search": {"everyone": "true", "q": "fill"},
            "title sort": {"everyone": "true", "sort": "title"},
            "oldest": {"everyone": "true", "sort": "oldest"},
            "closed": {"everyone": "true", "sort": "closed"},
            "page": {"everyone": "true", "page": 2, "page_size": 2},
            "like escape": {"everyone": "true", "q": "100%_"},
        }.items():
            r = bob.get("/api/claims/history", params=params)
            assert r.status_code == 200, (label, r.text)
            snapshot(label, r.json())
        for bad in ({"state": "x"}, {"sort": "x"}, {"page_size": 101}, {"media_type": "x"}):
            assert bob.get("/api/claims/history", params=bad).status_code == 422
        snapshot("detail", bob.get(f"/api/claims/{ids[0]}").json())
        snapshot("missing", bob.get("/api/claims/9999").json())


def test_title_history(client, db, catalog, snapshot):
    as_member(client, db)
    db.execute(
        "UPDATE catalog_title SET original_title = 'Le Show', overview = 'About it', tagline = 'Tag',"
        " vote_average = 7.5, vote_count = 42, status = 'Ended', episode_count = 20, popularity = 3.5,"
        " original_language = 'en', origin_country = 'US,GB', series_type = 'Scripted',"
        " last_air_date = '2010-01-01', imdb_id = 'tt0000001' WHERE media_type = 'tv' AND tmdb_id = 100"
    )
    db.execute("INSERT INTO catalog_genre (media_type, id, name) VALUES ('tv', 18, 'Drama'), ('tv', 35, 'Comedy'), ('tv', 99, NULL)")
    db.execute("INSERT INTO catalog_title_genre (media_type, genre_id, tmdb_id) VALUES ('tv', 18, 100), ('tv', 35, 100), ('tv', 99, 100)")
    db.execute(
        "INSERT INTO catalog_episode_group_part (part_id, series_id, group_id, group_name, group_type, part_order,"
        " name, episode_count, first_season_number, first_episode_number, last_season_number, last_episode_number, air_date)"
        " VALUES ('p2', 100, 'g1', 'DVD', 3, 2, 'Volume 2', 10, 1, 11, 2, 5, '2005-01-01'),"
        " ('p1', 100, 'g1', 'DVD', 3, 1, 'Volume 1', 10, 1, 1, 1, 10, NULL),"
        " ('p3', 100, 'g0', 'Story', NULL, 1.5, 'Arc', NULL, NULL, NULL, NULL, NULL, NULL)"
    )
    db.execute("INSERT INTO title_block (media_type, tmdb_id, season_number, reason) VALUES ('tv', 100, NULL, 'Whole show'), ('tv', 100, 1, 'S1')")
    claim(client, SEASON)
    claim(client, {**SEASON, "season_number": 4}, confirm_unlisted=True)
    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    rid = db.execute(
        "INSERT INTO release (media_type, tmdb_id, season_number, variant_key, title_snapshot, name)"
        " VALUES ('tv', 100, 1, 'res=2160p', 'The Show', 'The.Show.S01') RETURNING id"
    ).fetchone()[0]
    db.execute(
        "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at, release_id, url, match_status)"
        " VALUES (%s, 's1', 'x', now(), %s, 'https://t/1', 'matched')",
        (source, rid),
    )
    db.execute(
        "INSERT INTO tracker_request (source_id, source_item_id, name, requested_at, status, reward_amount,"
        " media_type, tmdb_id, season_number, match_status, match_reason, match_detail)"
        " VALUES (%s, 'r1', 'The Show S03', now(), 'open', 100, 'tv', 100, 3, 'matched', 'whole_unit', NULL),"
        " (%s, 'r2', 'The Show S02', now(), 'pending', NULL, 'tv', 100, 2, 'matched', 'variant', 'extra')",
        (source, source),
    )
    snapshot("tv", client.get("/api/titles/tv/100/history").json())
    snapshot("movie", client.get("/api/titles/movie/100/history").json())
    snapshot("unknown", client.get("/api/titles/movie/5/history").json())
    snapshot("bad type", client.get("/api/titles/person/5/history").status_code)
    # Left the catalog: the claim's recorded name stands in.
    db.execute("DELETE FROM catalog_season WHERE series_id = 100")
    db.execute("DELETE FROM catalog_title WHERE media_type = 'tv' AND tmdb_id = 100")
    snapshot("removed", client.get("/api/titles/tv/100/history").json())
