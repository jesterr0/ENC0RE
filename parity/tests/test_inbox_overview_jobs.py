"""The inbox, the managers' review-queue overview and the core worker status
(from backend/tests/test_inbox.py, test_overview.py and test_worker_status.py)."""

import json

from conftest import answer, eventually, login, make_user, set_setting


def test_inbox(client, db, snapshot):
    ann = make_user(db, "ann")
    bob = make_user(db, "bob", "manager")
    for n in range(30):
        db.execute(
            "INSERT INTO inbox_notice (recipient_id, kind, title, message, created_at, read_at)"
            " VALUES (%s, 'claim.expired', %s, 'Body', timestamptz '2026-01-01T00:00:00Z' + %s * interval '1 hour',"
            " CASE WHEN %s %% 3 = 0 THEN timestamptz '2026-02-01T00:00:00Z' END)",
            (ann, f"Notice {n}", n % 25, n),
        )
    other = db.execute(
        "INSERT INTO inbox_notice (recipient_id, kind, title, message) VALUES (%s, 'x', 'Bob only', 'B') RETURNING id",
        (bob,),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO suggestion_removal_request (tmdb_id, title, reason, decision)"
        " VALUES (1, 'A', 'r', NULL), (2, 'B', 'r', NULL), (3, 'C', 'r', 'dismissed')"
    )
    assert client.get("/api/inbox").status_code == 401
    login(client, "ann")

    def titles(r):
        body = r.json()
        return [r.status_code, body["total"], [[i["title"], i["read_at"] is not None] for i in body["items"]]]

    snapshot("first page", titles(client.get("/api/inbox")))
    snapshot("full first", answer(client.get("/api/inbox", params={"page_size": 2})))
    snapshot("page 2 of 7", titles(client.get("/api/inbox", params={"page": 2, "page_size": 7})))
    snapshot("past the end", titles(client.get("/api/inbox", params={"page": 99})))
    for label, params in {
        "page zero": {"page": 0},
        "page size big": {"page_size": 101},
        "both": {"page": "x", "page_size": 0},
    }.items():
        snapshot(label, answer(client.get("/api/inbox", params=params)))
    snapshot("member counts", answer(client.get("/api/inbox/counts")))

    first = db.execute("SELECT id FROM inbox_notice WHERE title = 'Notice 1'").fetchone()[0]
    r = client.put(f"/api/inbox/{first}/read")
    snapshot("read", answer(r))
    again = client.put(f"/api/inbox/{first}/read")
    assert again.json()["read_at"] == r.json()["read_at"]
    snapshot("someone else's", answer(client.put(f"/api/inbox/{other}/read")))
    snapshot("missing", answer(client.put("/api/inbox/999999/read")))
    snapshot("not a number", answer(client.put("/api/inbox/abc/read")))
    assert eventually(lambda: client.get("/api/inbox/counts").json()["unread"] == 19)

    with client.browser(same_address=False) as b:
        login(b, "bob")
        snapshot("manager counts", answer(b.get("/api/inbox/counts")))


def test_review_queues(client, db, snapshot):
    make_user(db, "ann")
    boss = make_user(db, "boss", "manager")
    assert client.get("/api/settings/overview/review-queues").status_code == 401
    with client.browser(same_address=False) as b:
        login(b, "ann")
        snapshot("member", answer(b.get("/api/settings/overview/review-queues")))
    login(client, "boss")
    snapshot("empty", answer(client.get("/api/settings/overview/review-queues")))

    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    for n, (status, at) in enumerate([("unresolved", "2026-01-05T00:00:00Z"), ("unresolved", "2026-01-02T00:00:00Z"),
                                      ("matched", "2025-01-01T00:00:00Z")]):
        db.execute(
            "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at, match_status, ingested_at)"
            " VALUES (%s, %s, 'x', now(), %s, %s)",
            (source, f"s{n}", status, at),
        )
    for n, (status, at, withdrawn) in enumerate([
        ("unresolved", "2026-02-03T00:00:00Z", False), ("unresolved", "2026-02-01T00:00:00Z", True),
        ("dismissed", "2025-01-01T00:00:00Z", False), ("unresolved", "2026-02-02T00:00:00Z", False),
    ]):
        db.execute(
            "INSERT INTO tracker_request (source_id, source_item_id, name, requested_at, status, match_status,"
            " ingested_at, withdrawn_at) VALUES (%s, %s, 'req', now(), 'open', %s, %s, %s)",
            (source, f"r{n}", status, at, "2026-03-01T00:00:00Z" if withdrawn else None),
        )
    for tmdb, key, at in [(1, "res=1080p", "2026-03-01T00:00:00Z"), (2, "res=720p", "2026-03-04T00:00:00Z"),
                          (3, "res=999", "2026-03-02T00:00:00Z")]:
        db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, state, created_at)"
            " VALUES (%s, 'movie', %s, %s, 'x', 'active', %s)",
            (boss, tmdb, key, at),
        )
    snapshot("filled", client.get("/api/settings/overview/review-queues").json())
    body = client.get("/api/settings/overview/review-queues").json()
    snapshot("times", [body[k]["oldest_at"] for k in ("sightings", "requests", "claims")])


def test_worker_status(client, db, snapshot):
    make_user(db, "boss", "manager")
    make_user(db, "root", "admin")
    assert client.get("/api/worker-status").status_code == 401
    login(client, "boss")
    snapshot("no row", answer(client.get("/api/worker-status")))
    db.execute(
        "INSERT INTO worker_status (id, heartbeat_at, last_pass_at, tasks, requests) VALUES"
        " (1, now() - interval '5 minutes', now() - interval '6 minutes', %s::jsonb, %s::jsonb)",
        (json.dumps({
            "claim-expiry": {"finished_at": "2026-01-02T03:04:05.123456+00:00", "error": None},
            "release-matching": {"finished_at": "2026-01-02T03:04:06+00:00", "error": "Boom. See the worker log."},
            "unknown": {"finished_at": "2026-01-02T03:04:06+00:00"},
        }), json.dumps({"contribution": "2026-01-02T03:04:07.5+00:00"})),
    )
    body = client.get("/api/worker-status").json()
    snapshot("offline", body)
    snapshot("offline times", [[t["key"], t["last_run"], t["requested_at"]] for t in body["tasks"]])
    snapshot("manager request", answer(client.post("/api/worker-status/tasks/contribution")))

    with client.browser(same_address=False) as root:
        login(root, "root")
        snapshot("offline request", answer(root.post("/api/worker-status/tasks/contribution")))
        snapshot("unknown task", answer(root.post("/api/worker-status/tasks/nope")))
        db.execute("UPDATE worker_status SET heartbeat_at = now()")
        snapshot("online", client.get("/api/worker-status").json()["online"])
        r = root.post("/api/worker-status/tasks/contribution")
        snapshot("already requested", answer(r))
        r = root.post("/api/worker-status/tasks/log-retention")
        assert r.status_code == 202
        at = r.json()["requested_at"]
        again = root.post("/api/worker-status/tasks/log-retention")
        assert again.json()["requested_at"] == at
        assert eventually(lambda: db.execute(
            "SELECT requests ? 'log-retention' FROM worker_status").fetchone()[0])
        stored = db.execute("SELECT requests->>'log-retention' FROM worker_status").fetchone()[0]
        assert stored[:4] == at[:4]
        snapshot("stored format", [stored[-6:], len(stored) in (25, 32)])
        listed = {t["key"]: t["requested_at"] for t in client.get("/api/worker-status").json()["tasks"]}
        assert listed["log-retention"] == at
        rows = db.execute(
            "SELECT actor_name, action, target_type, details FROM activity_entry ORDER BY id").fetchall()
        snapshot("activity", [list(r) for r in rows])


def test_attention(client, db):
    """What the staff header shows (Rust only, so no recorded snapshot)."""
    url = "/api/settings/overview/attention"
    ann = make_user(db, "ann")
    make_user(db, "boss", "manager")
    make_user(db, "root", "admin")
    assert client.get(url).status_code == 401
    with client.browser(same_address=False) as b:
        login(b, "ann")
        assert b.get(url).status_code == 403
    login(client, "boss")
    assert client.get(url).json() == {"completion_requests": 0, "sightings": 0, "problems": []}

    def source(name, enabled=True, beat="0 seconds", jobs=None):
        return db.execute(
            "INSERT INTO release_source (name, label, token_hash, enabled, job_state)"
            " VALUES (%s, %s, %s, %s, CASE WHEN %s::jsonb IS NULL THEN '{}' ELSE"
            " jsonb_build_object('heartbeat', now() - %s::interval, 'jobs', %s::jsonb) END) RETURNING id",
            (name, name.upper(), name, enabled, jobs and json.dumps(jobs), beat, jobs and json.dumps(jobs)),
        ).fetchone()[0]

    failed = {"label": "Latest sync", "result": "failed"}
    lst = source("lst", jobs={"poll": failed, "sweep": {"label": "Sweep", "result": "failed"},
                              "requests": {"label": "Request sync", "result": "succeeded"}})
    source("off", enabled=False, jobs={"poll": failed})
    source("old", beat="5 minutes", jobs={"sweep": {"label": "Sweep", "result": "succeeded"}})
    source("quiet")
    for key, state, age in [("irc", "down", 0), ("web", "ok", 600), ("fine", "ok", 0), ("slow", "degraded", 0)]:
        db.execute(
            "INSERT INTO extension_status (source_id, key, label, state, ttl_seconds, reported_at)"
            " VALUES (%s, %s, %s, %s, 300, now() - %s * interval '1 second')",
            (lst, key, key.title(), state, age),
        )
    db.execute(
        "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at, match_status)"
        " VALUES (%s, '1', 'x', now(), 'unresolved'), (%s, '2', 'x', now(), 'matched')",
        (lst, lst),
    )
    db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, state,"
        " completion_requested_at, completion_request_reason)"
        " VALUES (%s, 'movie', 1, 'res=1080p', 'x', 'active', now(), 'Done'),"
        " (%s, 'movie', 2, 'res=1080p', 'x', 'active', NULL, NULL)",
        (ann, ann),
    )
    assert client.get(url).json() == {
        "completion_requests": 1,
        "sightings": 1,
        "problems": [
            {"source": "LST", "message": "Latest sync, Sweep failed"},
            {"source": "OLD", "message": "adapter offline"},
            {"source": "LST", "message": "Irc down"},
            {"source": "LST", "message": "Web down"},
        ],
    }
    # Only administrators decide requests: a manager isn't told about them.
    set_setting(db, "claims.manual_completion_role", "admin")
    assert client.get(url).json()["completion_requests"] == 0
    with client.browser(same_address=False) as root:
        login(root, "root")
        assert root.get(url).json()["completion_requests"] == 1
