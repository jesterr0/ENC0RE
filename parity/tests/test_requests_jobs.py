"""The tracker requests pages (members' list, settings, managers' review) and
source job telemetry (from backend/tests/test_request_views.py and
test_ingest.py)."""

import hashlib
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from conftest import answer, login, make_user, run_task, set_setting

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}
TOKENS = {"tracker": "cs_tracker", "other": "cs_other"}


def bearer(name):
    return {"Authorization": f"Bearer {TOKENS[name]}"}


@pytest.fixture
def world(db):
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title) VALUES"
        " ('tv', 1399, 'Show'), ('movie', 603, 'Movie'), ('movie', 604, 'Other Movie')")
    db.execute("INSERT INTO catalog_season (series_id, season_number) VALUES (1399, 1), (1399, 2)")
    for name, token in TOKENS.items():
        db.execute("INSERT INTO release_source (name, label, mode, token_hash) VALUES (%s, %s, 'trusted', %s)",
                   (name, name.title(), hashlib.sha256(token.encode()).hexdigest()))
    set_setting(db, "matching.group_tags", ["GRP"])
    return db


def ask(client, source, *items):
    body = {"contract": "1.0", "requests": [
        {"source_item_id": item, "name": name, "external_ids": ids,
         "requested_at": (T0 + timedelta(hours=hours)).isoformat(), **extra}
        for item, name, ids, hours, extra in items]}
    r = client.post("/api/ingest/v1/requests", headers=bearer(source), json=body)
    assert r.status_code == 200, r.text


def q(item, name, ids=MOVIE, hours=0, **extra):
    return (item, name, ids, hours, extra)


def standard(client, db):
    ask(client, "tracker",
        q("big", "Movie 1999 2160p", hours=5, reward={"amount": 10, "unit": "BP"}, url="https://t.example/big"),
        q("small", "Movie 1999 1080p", hours=1, reward={"amount": 2.5, "unit": "BP"}, claimed_on_tracker=True),
        q("old", "Show S01 2160p", SHOW, hours=-10),
        q("new", "Show S02 1080p", SHOW, hours=10),
        q("pending", "Show S01E02 2160p", SHOW, status="pending"),
        q("filled", "Movie 1999", status="filled"),
        q("unknown", "Mystery 2160p", {}),
        q("gone", "Movie 1999 720p", hours=3))
    ask(client, "other", q("o1", "Movie 1999 2160p", hours=2), q("o2", "Weird S01-S03", SHOW, hours=4))
    r = client.post("/api/ingest/v1/request-withdrawals", headers=bearer("tracker"),
                    json={"contract": "1.0", "source_item_ids": ["gone"]})
    assert r.status_code == 200, r.text
    ann = make_user(db, "ann")
    db.execute("INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot)"
               " VALUES (%s, 'tv', 1399, 1, 'res=2160p', 'Show')", (ann,))
    run_task("request-matching")


def ids(db):
    return dict(db.execute("SELECT source_item_id, id FROM tracker_request").fetchall())


def test_members_list_and_filters(client, world, snapshot):
    assert client.get("/api/requests").status_code == 401
    standard(client, world)
    make_user(world, "bob")
    login(client, "bob")
    for label, params in {
        "all": {},
        "open": {"state": "open"},
        "pending": {"state": "pending"},
        "filled": {"state": "filled"},
        "other": {"source": "other"},
        "nope": {"source": "nope"},
        "movies": {"media_type": "movie"},
        "page": {"page": 2, "page_size": 3},
        "bad": {"state": "closed", "source": "x" * 33, "media_type": "book", "page": 0, "page_size": "x"},
    }.items():
        r = client.get("/api/requests", params=params)
        snapshot(label, answer(r))


def test_settings(client, world, snapshot):
    make_user(world, "bob")
    make_user(world, "boss", "manager")
    make_user(world, "root", "admin")
    for name in ["bob", "boss"]:
        with client.browser(same_address=False) as b:
            login(b, name)
            snapshot(f"{name} get", answer(b.get("/api/requests/settings")))
            snapshot(f"{name} patch", answer(b.patch("/api/requests/settings", json={"strip": True})))
    login(client, "root")
    snapshot("get", answer(client.get("/api/requests/settings")))
    for label, body in {"on": {"strip": True}, "again": {"strip": True}, "nothing": {},
                        "null": {"strip": None}, "off": {"strip": False}}.items():
        snapshot(f"patch {label}", answer(client.patch("/api/requests/settings", json=body)))
    # Wrong JSON types come from the Rust core's generic body reader: status only.
    assert client.patch("/api/requests/settings", json={"strip": "maybe"}).status_code == 422
    snapshot("activity", [list(r) for r in world.execute(
        "SELECT actor_name, action, target_type, details FROM activity_entry ORDER BY id")])


def test_review_set_title_and_dismiss(client, world, snapshot):
    standard(client, world)
    found = ids(world)
    with client.browser(same_address=False) as bob:
        make_user(world, "bob")
        login(bob, "bob")
        snapshot("member review", answer(bob.get("/api/requests/review")))
        snapshot("member title", answer(bob.post(f"/api/requests/{found['unknown']}/title",
                                                 json={"media_type": "movie", "tmdb_id": 604})))
    make_user(world, "boss", "manager")
    login(client, "boss")
    snapshot("review", answer(client.get("/api/requests/review")))
    snapshot("review page", answer(client.get("/api/requests/review", params={"page_size": 101})))

    title = f"/api/requests/{found['unknown']}/title"
    for label, (path, body) in {
        "movie": (title, {"media_type": "movie", "tmdb_id": 604}),
        "movie season": (title, {"media_type": "movie", "tmdb_id": 604, "season_number": 1}),
        "not in catalog": (title, {"media_type": "movie", "tmdb_id": 999}),
        "invalid": (title, {"media_type": "book", "tmdb_id": 0, "season_number": 10000}),
        "season": (f"/api/requests/{found['o2']}/title", {"media_type": "tv", "tmdb_id": 1399, "season_number": 2}),
        "withdrawn": (f"/api/requests/{found['gone']}/title", {"media_type": "movie", "tmdb_id": 603}),
        "no such": ("/api/requests/999999/title", {"media_type": "movie", "tmdb_id": 603}),
    }.items():
        snapshot(f"title {label}", answer(client.post(path, json=body)))
    assert client.post(title, json={}).status_code == 422  # status only, as above
    run_task("request-matching")
    snapshot("after matching", answer(client.get("/api/requests", params={"page_size": 100})))

    # Dismissing: only a request waiting for review.
    ask(client, "other", q("o3", "Strange", {}), q("o4", "Stranger", {}))
    run_task("request-matching")
    found = ids(world)
    for label, (rid, body) in {
        "matched": (found["big"], {}),
        "too long": (found["o3"], {"reason": "x" * 501}),
        "no body": (found["o3"], None),
        "with reason": (found["o3"], {"reason": "  Not a real title  "}),
        "again": (found["o3"], {}),
        "plain": (found["o4"], {"reason": "   "}),
        "missing": (999999, {}),
    }.items():
        snapshot(f"dismiss {label}", answer(client.post(f"/api/requests/{rid}/dismiss", json=body)))
    snapshot("review after", answer(client.get("/api/requests/review")))
    snapshot("rows", [list(r) for r in world.execute(
        "SELECT source_item_id, match_status, match_detail, title_set, dismissed_at IS NOT NULL"
        " FROM tracker_request ORDER BY source_item_id")])
    snapshot("activity", [list(r) for r in world.execute(
        "SELECT actor_name, action, target_type, target_label, details FROM activity_entry ORDER BY id")])


# ---------------------------------------------------------------- source jobs

JOBS = "/api/ingest/v1/jobs"


def test_source_jobs_queue_and_restart(client, world, snapshot):
    make_user(world, "root", "admin")
    login(client, "root")
    tracker, other = (world.execute("SELECT id FROM release_source WHERE name = %s", (n,)).fetchone()[0]
                      for n in ("tracker", "other"))
    queue = f"/api/source-jobs/{tracker}/sweep"
    instance = str(uuid4())
    body = {"instance": instance, "jobs": {"sweep": {"label": "Sweep", "next_at": "2026-12-01T10:00:00+02:00"},
                                           "index": {"label": "Index"}}}
    snapshot("unknown job", answer(client.post(queue)))
    snapshot("first beat", answer(client.put(JOBS, json=body, headers=bearer("tracker"))))
    snapshot("listed", answer(client.get("/api/source-jobs")))
    r = client.post(queue)
    snapshot("queued", answer(r))
    request = r.json()["queued"]
    again = client.post(queue)
    assert again.json()["queued"] == request
    snapshot("queued again", answer(again))
    snapshot("other source", answer(client.put(JOBS, json=body, headers=bearer("other"))))
    snapshot("pending", answer(client.put(JOBS, json=body, headers=bearer("tracker"))))

    body["jobs"]["sweep"].update(run_id=str(uuid4()).upper(), request_id=request["id"], started_at=request["at"],
                                 result="running", duration=0)
    snapshot("running", answer(client.put(JOBS, json=body, headers=bearer("tracker"))))
    snapshot("queue running", answer(client.post(queue)))
    snapshot("listed running", answer(client.get("/api/source-jobs")))

    replacement = {"instance": str(uuid4()), "jobs": {"sweep": {"label": "Sweep"}}}
    snapshot("replaced", answer(client.put(JOBS, json=replacement, headers=bearer("tracker"))))
    snapshot("retired", answer(client.put(JOBS, json=body, headers=bearer("tracker"))))
    snapshot("listed after", answer(client.get("/api/source-jobs")))

    world.execute("UPDATE release_source SET enabled = false WHERE id = %s", (tracker,))
    snapshot("disabled queue", answer(client.post(queue)))
    snapshot("disabled beat", answer(client.put(JOBS, json=replacement, headers=bearer("tracker"))))
    world.execute("UPDATE release_source SET enabled = true,"
                  " job_state = jsonb_set(job_state, '{heartbeat}', '\"2026-01-01T00:00:00+00:00\"') WHERE id = %s",
                  (tracker,))
    snapshot("offline", answer(client.post(queue)))
    snapshot("bad key", answer(client.post(f"/api/source-jobs/{tracker}/Bad_Key")))
    snapshot("no source", answer(client.post("/api/source-jobs/999999/sweep")))
    snapshot("activity", [list(r) for r in world.execute(
        "SELECT actor_name, action, target_label, details FROM activity_entry ORDER BY id")])
    assert other


def test_source_jobs_permissions_and_validation(client, world, snapshot):
    snapshot("anon list", answer(client.get("/api/source-jobs")))
    snapshot("no token", answer(client.put(JOBS, json={})))
    make_user(world, "boss", "manager")
    login(client, "boss")
    snapshot("manager list", answer(client.get("/api/source-jobs")))
    snapshot("manager queue", answer(client.post("/api/source-jobs/1/sweep")))
    ok = str(uuid4())
    for label, body in {
        "empty": {},
        "not an object": [1],
        "bad uuid": {"instance": "x", "jobs": {}},
        "short uuid": {"instance": "1234", "jobs": {}},
        "int uuid": {"instance": 5, "jobs": []},
        "bad key": {"instance": ok, "jobs": {"Bad": {"label": "x"}, "1x": {}}},
        "report": {"instance": ok, "jobs": {"a": {"label": "", "next_at": "2026-01-01T00:00:00",
                                                  "run_id": "nope", "started_at": "x", "result": "done",
                                                  "duration": -1, "error": "e" * 161}}},
        "report types": {"instance": ok, "jobs": {"a": {"label": 5, "duration": "x", "finished_at": True},
                                                  "b": "nope"}},
        "too many": {"instance": ok, "jobs": {f"j{i}": {"label": "x"} for i in range(33)}},
    }.items():
        r = client.put(JOBS, json=body, headers=bearer("tracker"))
        snapshot(label, answer(r))
    # Accepted forms: braces and urn UUIDs, numeric strings and Unix times.
    body = {"instance": "{" + ok + "}", "jobs": {"a": {
        "label": "A", "run_id": "urn:uuid:" + ok, "duration": "1.5", "started_at": 1767225600,
        "finished_at": "2026-01-01T00:00:00.5Z", "error": None, "extra": 1}}}
    snapshot("forms", answer(client.put(JOBS, json=body, headers=bearer("tracker"))))
    snapshot("state", world.execute("SELECT job_state->'jobs' FROM release_source WHERE name = 'tracker'").fetchone())
