"""Read API v1 with personal API tokens (from backend/tests/test_api_tokens.py,
test_api_v1_write.py and the v1 cases of test_releases.py, test_tools.py,
test_request_events.py, test_blocks.py, test_labels.py, test_qualifiers.py).

Tokens are inserted as rows (their SHA-256), so a test doesn't race the Python
core's commit after the token was created through the browser API."""

import hashlib
import secrets

import pytest

from conftest import PYDANTIC_TIME, answer, eventually, login, make_user, set_setting
from test_matching import use_profile  # noqa: F401  (fixture)
from test_requests_jobs import standard as standard_requests
from test_requests_jobs import world  # noqa: F401  (fixture)
from test_sources_releases import releases  # noqa: F401  (fixture)
from test_sources_releases import standard as standard_releases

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


def token(db, user_id: int, scope: str = "read") -> dict:
    """Authorization header for a new token of `user_id`."""
    value = "pt_" + secrets.token_urlsafe(32)
    db.execute(
        "INSERT INTO api_token (user_id, name, token_hash, scope) VALUES (%s, %s, %s, %s)",
        (user_id, f"t-{scope}", hashlib.sha256(value.encode()).hexdigest(), scope),
    )
    return {"Authorization": f"Bearer {value}"}


def me(r):
    """/me with member_since reduced to whether it is in pydantic's form."""
    status, body = answer(r)
    if status == 200:
        assert PYDANTIC_TIME.match(body["member_since"]), body["member_since"]
        body["member_since"] = "<member_since>"
    return [status, body]


def with_headers(r, *names):
    status, body = answer(r)
    return [status, body, {n: r.headers.get(n) for n in names}]


@pytest.fixture
def catalog(db):
    # Movie 100 and series 100 share a TMDb ID on purpose.
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title, release_date, poster_path, imdb_id) VALUES"
        " ('movie', 100, 'The Movie', '1999-03-31', '/m.jpg', NULL), ('tv', 100, 'The Show', NULL, NULL, 'tt0000100')"
    )
    db.execute(
        "INSERT INTO catalog_season (series_id, season_number, name, episode_count, air_date) VALUES"
        " (100, 1, 'Season 1', 8, '2001-02-03'), (100, 2, 'Season 2', NULL, NULL)"
    )


def claim_row(db, member: int, media_type="tv", season=2, key="res=1080p", state="active", title="The Show",
              created="now()") -> int:
    expires = "now() + interval '30 days'" if state == "active" else "NULL"
    closed = "NULL" if state == "active" else "now()"
    return db.execute(
        f"INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, state,"
        f" created_at, expires_at, closed_at) VALUES (%s, %s, 100, %s, %s, %s, %s, {created}, {expires}, {closed})"
        " RETURNING id",
        (member, media_type, season if media_type == "tv" else None, key, title, state),
    ).fetchone()[0]


# ---------------------------------------------------------------- authentication


def test_authentication(client, db, snapshot):
    ann = make_user(db, "ann")
    good = token(db, ann)
    for label, header in {"none": None, "empty": "", "scheme only": "Bearer",
                          "basic": "Basic dXNlcjpwYXNz", "no scheme": "pt_abc", "lower": None}.items():
        headers = {} if header is None else {"Authorization": header}
        if label == "lower":
            headers = {"Authorization": "bearer   " + good["Authorization"].split(" ", 1)[1]}
        r = client.get("/api/v1/me", headers=headers)
        snapshot(label, [*me(r), {n: r.headers.get(n) for n in ("www-authenticate", "cache-control")}])

    # The cookie isn't a token.
    with client.browser(same_address=False) as b:
        login(b, "ann")
        snapshot("cookie", answer(b.get("/api/v1/me")))
        # A token is refused outside the read API.
        assert b.get("/api/session", headers=good).json()["user"]["username"] == "ann"
    with client.browser(same_address=False) as anon:
        assert anon.get("/api/session", headers=good).json()["user"] is None
        assert anon.get("/api/me/claims", headers=good).status_code == 401
        assert anon.get("/api/ingest/v1/source", headers=good).status_code == 401

    # Wrong tokens count toward the login limit of the address.
    with client.browser(same_address=False) as anon:
        for i in range(10):
            r = anon.get("/api/v1/me", headers={"Authorization": "Bearer pt_" + "x" * 43})
            if i == 0:
                snapshot("invalid", with_headers(r, "www-authenticate"))
            assert r.status_code == 401
        r = anon.get("/api/v1/me", headers=good)
        status, body = answer(r)
        snapshot("limited", [status, body])
        assert 0 < int(r.headers["retry-after"]) <= 900
        r = anon.post("/api/auth/login", json={"username": "ann", "password": "whatever-password"},
                      headers={"X-CSRF-Token": "x"})
        assert r.status_code == 429
    with client.browser(same_address=False) as other:
        assert other.get("/api/v1/me", headers=good).status_code == 200

    # Two-factor required and not set up.
    set_setting(db, "auth.require_two_factor", "everyone")
    snapshot("two factor", answer(client.get("/api/v1/me", headers=good)))
    set_setting(db, "auth.require_two_factor", "off")

    # A deactivated member's token is refused even if still stored.
    db.execute("UPDATE app_user SET is_active = false WHERE id = %s", (ann,))
    snapshot("deactivated", answer(client.get("/api/v1/me", headers=good)))
    db.execute("UPDATE app_user SET is_active = true WHERE id = %s", (ann,))

    # Revoked.
    db.execute("DELETE FROM api_token")
    snapshot("revoked", answer(client.get("/api/v1/me", headers=good)))


def test_last_used_is_recorded(client, db):
    ann = make_user(db, "ann")
    headers = token(db, ann)
    assert client.get("/api/v1/me", headers=headers).status_code == 200
    assert eventually(lambda: db.execute("SELECT last_used_at IS NOT NULL FROM api_token").fetchone()[0])
    assert eventually(lambda: db.execute("SELECT last_seen_at IS NOT NULL FROM app_user").fetchone()[0])


def test_every_route_needs_a_token_and_writes_a_write_token(client, db, snapshot):
    routes = [("GET", "/api/v1/me"), ("GET", "/api/v1/claims"), ("POST", "/api/v1/claims"),
              ("GET", "/api/v1/claims/check"), ("POST", "/api/v1/claims/1/cancel"),
              ("POST", "/api/v1/claims/1/renew"), ("GET", "/api/v1/titles/tv/100"),
              ("GET", "/api/v1/releases"), ("GET", "/api/v1/tools"), ("GET", "/api/v1/requests"),
              ("GET", "/api/v1/lists"), ("POST", "/api/v1/lists"), ("GET", "/api/v1/lists/1"),
              ("PATCH", "/api/v1/lists/1"), ("POST", "/api/v1/lists/1/items"),
              ("PATCH", "/api/v1/lists/1/items/1"), ("DELETE", "/api/v1/lists/1/items/1"),
              ("GET", "/api/v1/lists/1/export")]
    for method, path in routes:
        snapshot(f"anonymous {method} {path}", answer(client.request(method, path)))
    read = token(db, make_user(db, "ann"))
    for method, path in routes:
        if method != "GET":
            snapshot(f"read {method} {path}", answer(client.request(method, path, headers=read, json={})))
    # A body that isn't JSON is refused before the token is looked at, as FastAPI decodes it first.
    r = client.post("/api/v1/lists", content=b"{nope", headers={"Content-Type": "application/json"})
    snapshot("bad json, no token", answer(r))
    assert client.post("/api/v1/me", headers=read).status_code == 405
    assert client.delete("/api/v1/lists/1", headers=read).status_code == 405


# ---------------------------------------------------------------- /me


def test_me(client, db, snapshot):
    boss = make_user(db, "boss", role="admin")
    set_setting(db, "group.name", "My Group")
    headers = token(db, boss)
    snapshot("contribution off", me(client.get("/api/v1/me", headers=headers)))

    ann = make_user(db, "ann")
    db.execute(
        "INSERT INTO member_label (slug, name, color, icon, visible, position) VALUES"
        " ('crew', 'Crew', '#112233', 'star', true, 2), ('vip', 'VIP', '#aabbcc', NULL, true, 1),"
        " ('secret', 'Secret', '#000000', NULL, false, 0)"
    )
    db.execute("INSERT INTO member_label_assignment (user_id, label_id) SELECT %s, id FROM member_label", (ann,))
    set_setting(db, "contribution.enabled", True)
    set_setting(db, "contribution.minimum", 5)
    db.execute("UPDATE app_user SET created_at = now() - interval '400 days' WHERE id = %s", (ann,))
    db.execute(
        "INSERT INTO contribution_entry (member_id, kind, points, earned_at, category) VALUES"
        " (%s, 'adjustment', 2.5, now() - interval '1 day', 'bonus'),"
        " (%s, 'adjustment', 4, now() - interval '1000 days', 'bonus')",
        (ann, ann),
    )
    snapshot("member", me(client.get("/api/v1/me", headers=token(db, ann))))
    snapshot("no entries", me(client.get("/api/v1/me", headers=headers)))


# ---------------------------------------------------------------- /claims


def test_claims_list(client, db, catalog, snapshot, use_profile):  # noqa: F811
    use_profile(QUALIFIED)
    ann = make_user(db, "ann")
    bob = make_user(db, "bob")
    claim_row(db, bob, "movie")
    first = claim_row(db, ann, season=2, state="canceled", created="now() - interval '2 days'")
    claim_row(db, ann, season=1, key="cut=directors|res=1080p", created="now() - interval '1 day'")
    claim_row(db, ann, "movie", key="res=2160p", state="completed")
    db.execute("UPDATE claim SET completion_mode = 'manual' WHERE state = 'completed'")
    db.execute("UPDATE claim SET close_reason = 'changed my mind' WHERE id = %s", (first,))
    headers = token(db, ann)
    for label, query in {
        "all": "",
        "canceled": "?state=canceled",
        "page 2": "?page=2&page_size=1",
        "attributes": "?include=attributes",
        "attributes twice": "?include=attributes&include=attributes&state=active",
        "past the end": "?page=9",
        "bad": "?state=bogus&include=nope&include=attributes&include=x&page=0&page_size=101",
        "not ints": "?page=a&page_size=1.5",
        "empty state": "?state=",
    }.items():
        snapshot(label, answer(client.get(f"/api/v1/claims{query}", headers=headers)))


def test_claim_check_and_create(client, db, catalog, snapshot, use_profile):  # noqa: F811
    use_profile(QUALIFIED)
    ann = make_user(db, "ann")
    bob = make_user(db, "bob")
    read = token(db, ann)
    write = token(db, ann, "write")
    claim_row(db, bob, season=1)
    for label, query in {
        "open": "?media_type=tv&tmdb_id=100&season_number=2&variant_key=res%3D1080p",
        "owned": "?media_type=tv&tmdb_id=100&season_number=1&variant_key=res%3D1080p",
        "unlisted": "?media_type=tv&tmdb_id=100&season_number=7&variant_key=res%3D1080p",
        "qualified": "?media_type=movie&tmdb_id=100&variant_key=res%3D2160p&qualifier=cut%3Ddirectors",
        "unknown qualifier": "?media_type=movie&tmdb_id=100&variant_key=res%3D2160p&qualifier=cut%3Dnope",
        "missing": "",
        "bad": "?media_type=book&tmdb_id=0&variant_key=&season_number=-1" + "&qualifier=a%3Db" * 9,
    }.items():
        snapshot(f"check {label}", answer(client.get(f"/api/v1/claims/check{query}", headers=read)))

    for label, body in {
        "types": {"media_type": "book", "tmdb_id": "x", "season_number": 1.5, "variant_key": 3,
                  "qualifiers": [], "confirm": "maybe", "notes": 5},
        "ranges": {"media_type": "tv", "tmdb_id": 0, "season_number": 10000, "variant_key": "",
                   "qualifiers": {str(i): "v" for i in range(9)}, "notes": "x" * 1001},
        "qualifier values": {**MOVIE, "qualifiers": {"cut": 5, "x": None}},
        "missing": {},
        "list": [],
        "unknown variant": {**MOVIE, "variant_key": "res=480p"},
        "unknown qualifier": {**MOVIE, "qualifiers": {"cut": "nope"}},
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/v1/claims", headers=write, json=body)))
    snapshot("create empty body", answer(client.post("/api/v1/claims", headers=write)))

    r = client.post("/api/v1/claims", headers=write, json={**SEASON, "notes": "private", "qualifiers": {"cut": None}})
    snapshot("created", answer(r))
    assert eventually(lambda: db.execute("SELECT count(*) FROM claim WHERE member_id = %s", (ann,)).fetchone()[0] == 1)
    snapshot("taken", answer(client.post("/api/v1/claims", headers=write, json=SEASON)))
    r = client.post("/api/v1/claims", headers=write,
                    json={**MOVIE, "variant_key": "res=2160p", "qualifiers": {"cut": "directors"}, "confirm": True})
    snapshot("created qualified", answer(r))
    r = client.post("/api/v1/claims", headers=write, json={**SEASON, "season_number": 7})
    snapshot("unlisted", answer(r))
    r = client.post("/api/v1/claims", headers=write, json={**SEASON, "season_number": 7, "confirm_unlisted": True})
    snapshot("unlisted confirmed", answer(r))


def test_public_label(client, db, catalog):
    ann = token(db, make_user(db, "ann"), "write")
    bob = token(db, make_user(db, "bob"))
    r = client.post("/api/v1/claims", headers=ann, json={**SEASON, "public_label": " REPACK "})
    assert r.status_code == 201, r.text
    assert r.json()["public_label"] == "REPACK"
    assert client.get("/api/v1/claims", headers=ann).json()["items"][0]["public_label"] == "REPACK"
    works = client.get(f"/api/v1/titles/tv/{SEASON['tmdb_id']}", headers=bob).json()["works"]
    assert [w["claim"]["public_label"] for w in works if w["claim"]] == ["REPACK"]
    r = client.post("/api/v1/claims", headers=ann, json={**MOVIE, "public_label": "x" * 41})
    assert r.status_code == 422


def test_cancel_and_renew(client, db, catalog, snapshot):
    ann = make_user(db, "ann")
    bob = make_user(db, "boss", role="manager")
    write = token(db, ann, "write")
    boss_write = token(db, bob, "write")
    mine = claim_row(db, ann, season=1)
    other = claim_row(db, bob, season=2)
    done = claim_row(db, ann, "movie", state="canceled")

    for label, (path, body) in {
        "bad path and body": ("/api/v1/claims/0/cancel", {"reason": 5}),
        "not an int": ("/api/v1/claims/abc/cancel", {"reason": "x" * 501}),
        "too big": ("/api/v1/claims/9223372036854775808/cancel", []),
        "someone else's": (f"/api/v1/claims/{other}/cancel", {}),
        "missing": ("/api/v1/claims/999999/cancel", {}),
        "closed": (f"/api/v1/claims/{done}/cancel", {}),
    }.items():
        snapshot(f"cancel {label}", answer(client.post(path, headers=write, json=body)))
    snapshot("cancel no body", answer(client.post(f"/api/v1/claims/{mine}/cancel", headers=write)))
    # A manager's token still touches only their own claims.
    snapshot("manager cancels a member's", answer(client.post(f"/api/v1/claims/{mine}/cancel", headers=boss_write, json={})))

    for label, path in {"bad path": "/api/v1/claims/0/renew", "someone else's": f"/api/v1/claims/{other}/renew",
                        "too early": f"/api/v1/claims/{mine}/renew", "closed": f"/api/v1/claims/{done}/renew"}.items():
        snapshot(f"renew {label}", answer(client.post(path, headers=write)))
    set_setting(db, "claims.lifetime_days", 30)
    db.execute("UPDATE claim SET expires_at = now() + interval '1 day' WHERE id = %s", (mine,))
    snapshot("renewed", answer(client.post(f"/api/v1/claims/{mine}/renew", headers=write)))
    assert eventually(lambda: db.execute("SELECT renewed_at IS NOT NULL FROM claim WHERE id = %s", (mine,)).fetchone()[0])

    snapshot("canceled", answer(client.post(f"/api/v1/claims/{mine}/cancel", headers=write, json={"reason": " done "})))
    assert eventually(lambda: db.execute("SELECT state FROM claim WHERE id = %s", (mine,)).fetchone()[0] == "canceled")
    snapshot("events", [list(r) for r in db.execute(
        "SELECT e.kind, a.username, e.reason FROM claim_event e LEFT JOIN app_user a ON a.id = e.actor_id ORDER BY e.id")])
    snapshot("activity", [list(r) for r in db.execute("SELECT action FROM activity_entry ORDER BY id")])


# ---------------------------------------------------------------- /titles


def test_title(client, db, catalog, snapshot, use_profile):  # noqa: F811
    use_profile(QUALIFIED)
    ann = make_user(db, "ann")
    headers = token(db, ann)
    claim_row(db, ann, season=2)
    claim_row(db, ann, season=1, key="cut=extended|res=2160p")
    claim_row(db, ann, season=1, key="res=2160p", state="canceled")
    claim_row(db, ann, season=7, key="res=1080p")
    db.execute(
        "INSERT INTO release (media_type, tmdb_id, season_number, variant_key, title_snapshot, name, first_seen_at)"
        " VALUES ('tv', 100, 1, 'res=1080p', 'The Show', 'The.Show.S01.1080p-GRP', now() - interval '1 day'),"
        " ('tv', 100, 2, 'res=1080p', 'The Show', 'The.Show.S02.1080p-GRP', now()),"
        " ('tv', 100, 1, 'cut=directors|res=1080p', 'The Show', NULL, now()),"
        " ('movie', 100, NULL, 'res=2160p', 'The Movie', 'The.Movie.2160p-GRP', now())"
    )
    db.execute("INSERT INTO title_block (media_type, tmdb_id, season_number, reason) VALUES"
               " ('tv', 100, 2, 'Waiting for the remux'), ('tv', 100, NULL, 'Whole show')")
    snapshot("tv", answer(client.get("/api/v1/titles/tv/100", headers=headers)))
    snapshot("movie", answer(client.get("/api/v1/titles/movie/100", headers=headers)))
    snapshot("unknown", answer(client.get("/api/v1/titles/movie/424242", headers=headers)))
    snapshot("bad path", answer(client.get("/api/v1/titles/book/abc", headers=headers)))
    snapshot("bad type", answer(client.get("/api/v1/titles/book/1", headers=headers)))
    # Left the catalog: the name recorded with a claim.
    claim_row(db, ann, "movie", key="res=1080p", title="Gone Movie")
    db.execute("UPDATE claim SET tmdb_id = 555 WHERE title_snapshot = 'Gone Movie'")
    snapshot("not in catalog", answer(client.get("/api/v1/titles/movie/555", headers=headers)))


# ---------------------------------------------------------------- /releases, /requests, /tools


def test_releases(client, releases, snapshot):  # noqa: F811
    standard_releases(client)
    headers = token(releases, make_user(releases, "bob"))
    # Withdrawn on archive, still seen on tracker: left out of seen_on here.
    releases.execute("UPDATE sighting SET withdrawn_at = now() WHERE source_item_id = 'a1'")
    for label, params in {
        "all": {},
        "tracker": {"seen_on": "tracker"},
        "archive not tracker": {"seen_on": "archive", "not_seen_on": "tracker"},
        "movies": {"media_type": "movie"},
        "2160p": {"variant_key": "res=2160p"},
        "title": {"q": "matrix"},
        "blank": {"q": "  ", "media_type": "", "seen_on": ""},
        "page 2": {"page": 2, "page_size": 1},
        "qualifier ignored": {"qualifier": "cut=directors"},
        "bad": {"q": "x" * 101, "media_type": "book", "variant_key": "x" * 256, "seen_on": "x" * 33,
                "not_seen_on": "x" * 33, "page": 0, "page_size": 101},
    }.items():
        snapshot(label, answer(client.get("/api/v1/releases", params=params, headers=headers)))


def test_requests(client, world, snapshot):  # noqa: F811
    standard_requests(client, world)
    headers = token(world, make_user(world, "bob"))
    for label, params in {
        "default": {},
        "all": {"status": "all"},
        "pending": {"status": "pending"},
        "filled": {"status": "filled"},
        "other source": {"status": "all", "source": "other"},
        "shows": {"status": "all", "media_type": "tv"},
        "page": {"status": "all", "page": 2, "page_size": 3},
        "bad": {"status": "done", "media_type": "book", "source": "x" * 33, "page": 0, "page_size": 0},
        "state is not a filter": {"state": "pending"},
    }.items():
        snapshot(label, answer(client.get("/api/v1/requests", params=params, headers=headers)))


def test_tools(client, db, snapshot):
    ann = make_user(db, "ann")
    headers = token(db, ann)
    snapshot("off", answer(client.get("/api/v1/tools", headers=headers)))
    set_setting(db, "tools.enabled", True)
    snapshot("none", answer(client.get("/api/v1/tools", headers=headers)))
    db.execute("INSERT INTO tool (name, download_url, position) VALUES ('Encoder', 'https://e.example', 2),"
               " ('Muxer', NULL, 1), ('Empty', NULL, 3)")
    db.execute("INSERT INTO tool_release (tool_id, version, changelog, important, created_at)"
               " SELECT id, v, '', imp, now() - (n || ' days')::interval FROM tool,"
               " (VALUES ('1.0', false, 3), ('1.1', true, 2)) AS x(v, imp, n) WHERE name = 'Encoder'")
    db.execute("INSERT INTO tool_release (tool_id, version, changelog) SELECT id, '0.9', '' FROM tool WHERE name = 'Muxer'")
    db.execute("INSERT INTO tool_ack (member_id, tool_id, release_id) SELECT %s, tool_id, max(id) FROM tool_release"
               " WHERE tool_id = (SELECT id FROM tool WHERE name = 'Muxer') GROUP BY tool_id", (ann,))
    db.execute("INSERT INTO tool_ack (member_id, tool_id, release_id) SELECT %s, tool_id, min(id) FROM tool_release"
               " WHERE tool_id = (SELECT id FROM tool WHERE name = 'Encoder') GROUP BY tool_id", (ann,))
    snapshot("acks off", answer(client.get("/api/v1/tools", headers=headers)))
    set_setting(db, "tools.acknowledgments", True)
    snapshot("acks on", answer(client.get("/api/v1/tools", headers=headers)))


# ---------------------------------------------------------------- /lists


def test_lists(client, db, snapshot):
    ann = make_user(db, "ann")
    bob = make_user(db, "bob")
    read = token(db, ann)
    write = token(db, ann, "write")
    bob_write = token(db, bob, "write")

    for label, body in {
        "missing": {},
        "types": {"name": 5, "description": None, "visibility": "public"},
        "blank": {"name": "  ", "description": "x" * 2001},
        "nul": {"name": "a\x00b", "description": "c\x00"},
        "list": [],
    }.items():
        snapshot(f"create {label}", answer(client.post("/api/v1/lists", headers=write, json=body)))
    r = client.post("/api/v1/lists", headers=write, json={"name": "  Groceries\nand more ", "description": "  stuff \n"})
    snapshot("created", answer(r))
    mine = r.json()["id"]
    r = client.post("/api/v1/lists", headers=write, json={"name": "Shared", "visibility": "group"})
    group = r.json()["id"]
    r = client.post("/api/v1/lists", headers=bob_write, json={"name": "Bob's"})
    bobs = r.json()["id"]
    r = client.post("/api/v1/lists", headers=bob_write, json={"name": "Bob's view-only"})
    view_only = r.json()["id"]
    assert eventually(lambda: db.execute("SELECT count(*) FROM checklist").fetchone()[0] == 4)
    db.execute("INSERT INTO checklist_member (checklist_id, user_id, can_edit) VALUES (%s, %s, false)", (view_only, ann))

    for label, body in {
        "missing": {},
        "empty": {"items": []},
        "types": {"items": [5, {"title": None}, {"title": "ok", "note": 3, "done": "maybe"}]},
        "blank": {"items": [{"title": "  "}, {"title": "x" * 301, "note": "y" * 1001}]},
        "not a list": {"items": {"title": "x"}},
    }.items():
        snapshot(f"items {label}", answer(client.post(f"/api/v1/lists/{mine}/items", headers=write, json=body)))
    snapshot("items bad path", answer(client.post("/api/v1/lists/0/items", headers=write, json={"items": []})))
    r = client.post(f"/api/v1/lists/{mine}/items", headers=write, json={"items": [
        {"title": " Milk\r\nfresh "}, {"title": "Eggs", "note": " a dozen\nbrown ", "done": True}, {"title": "Bread", "done": 1}]})
    snapshot("items added", answer(r))
    item = r.json()[0]["id"]
    assert eventually(lambda: db.execute("SELECT count(*) FROM checklist_item").fetchone()[0] == 3)

    for label, (path, body) in {
        "bad ids": ("/api/v1/lists/x/items/0", {"title": ""}),
        "types": (f"/api/v1/lists/{mine}/items/{item}", {"title": 5, "note": [], "done": "maybe"}),
        "missing item": (f"/api/v1/lists/{mine}/items/999999", {"done": True}),
        "other list": (f"/api/v1/lists/{group}/items/{item}", {"done": True}),
        "nothing": (f"/api/v1/lists/{mine}/items/{item}", {}),
    }.items():
        snapshot(f"edit item {label}", answer(client.patch(path, headers=write, json=body)))
    r = client.patch(f"/api/v1/lists/{mine}/items/{item}", headers=write,
                     json={"title": " Oat milk\nunsweetened ", "note": None, "done": True})
    snapshot("item edited", answer(r))

    for label, (path, body) in {
        "types": (f"/api/v1/lists/{mine}", {"name": 5, "description": 3}),
        "blank": (f"/api/v1/lists/{mine}", {"name": " "}),
        "bob's": (f"/api/v1/lists/{bobs}", {"name": "Mine now"}),
        "view only": (f"/api/v1/lists/{view_only}", {"name": "Mine now"}),
        "bad path": ("/api/v1/lists/0", {"name": 5}),
    }.items():
        snapshot(f"edit list {label}", answer(client.patch(path, headers=write, json=body)))
    snapshot("edit list name only", answer(client.patch(f"/api/v1/lists/{mine}", headers=write, json={"name": " Food "})))
    assert eventually(lambda: db.execute("SELECT name FROM checklist WHERE id = %s", (mine,)).fetchone()[0] == "Food")
    snapshot("edit list description", answer(
        client.patch(f"/api/v1/lists/{mine}", headers=write, json={"name": None, "description": " weekly "})))
    assert eventually(lambda: db.execute("SELECT description FROM checklist WHERE id = %s", (mine,)).fetchone()[0] == "weekly")

    snapshot("lists", answer(client.get("/api/v1/lists", headers=read)))
    snapshot("bob's lists", answer(client.get("/api/v1/lists", headers=bob_write)))
    snapshot("get", answer(client.get(f"/api/v1/lists/{mine}", headers=read)))
    snapshot("get bob's", answer(client.get(f"/api/v1/lists/{bobs}", headers=read)))
    snapshot("get view only", answer(client.get(f"/api/v1/lists/{view_only}", headers=read)))
    snapshot("get bad", answer(client.get("/api/v1/lists/-1", headers=read)))
    r = client.get(f"/api/v1/lists/{mine}/export", headers=read)
    snapshot("export", [r.status_code, r.text, r.headers.get("content-type"), r.headers.get("content-disposition")])
    snapshot("export bob's", answer(client.get(f"/api/v1/lists/{bobs}/export", headers=read)))
    snapshot("view only items", answer(
        client.post(f"/api/v1/lists/{view_only}/items", headers=write, json={"items": [{"title": "x"}]})))

    snapshot("delete missing item", answer(client.delete(f"/api/v1/lists/{mine}/items/999999", headers=write)))
    snapshot("delete bad ids", answer(client.delete("/api/v1/lists/0/items/abc", headers=write)))
    snapshot("delete item", answer(client.delete(f"/api/v1/lists/{mine}/items/{item}", headers=write)))
    assert eventually(lambda: db.execute("SELECT count(*) FROM checklist_item").fetchone()[0] == 2)

    db.execute("INSERT INTO checklist_item (checklist_id, title) SELECT %s, 'x' || n FROM generate_series(1, 9997) n",
               (group,))
    snapshot("too many", answer(client.post(f"/api/v1/lists/{group}/items", headers=write,
                                            json={"items": [{"title": "a"}, {"title": "b"}, {"title": "c"}, {"title": "d"}]})))
    snapshot("last ones", [answer(client.post(f"/api/v1/lists/{group}/items", headers=write,
                                              json={"items": [{"title": "a"}, {"title": "b"}, {"title": "c"}]}))[0]])
