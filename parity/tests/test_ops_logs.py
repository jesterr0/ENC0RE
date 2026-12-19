"""Extension status, the weekly points report schedule, Settings → Logs and
log reports from extensions (from backend/tests/test_ops.py and
test_logs.py)."""

import hashlib
import json

from conftest import answer, eventually, login, make_user

TOKEN = "cs_parity-token"
OTHER = "cs_other-token"


def make_source(db, name, token, enabled=True):
    return db.execute(
        "INSERT INTO release_source (name, label, mode, enabled, token_hash) VALUES (%s, %s, 'review', %s, %s)"
        " RETURNING id",
        (name, name.title(), enabled, hashlib.sha256(token.encode()).hexdigest()),
    ).fetchone()[0]


def auth(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


def activity(db):
    return [list(r) for r in db.execute(
        "SELECT actor_name, action, target_type, details FROM activity_entry ORDER BY id")]


def test_extension_status(client, db, snapshot):
    make_user(db, "boss", "manager")
    a = make_source(db, "alpha", TOKEN)
    b = make_source(db, "beta", OTHER)
    off = make_source(db, "off", "cs_off-token", enabled=False)
    for source, key, label, state, detail, ttl, age in [
        (a, "disk", "Disk space", "ok", None, 300, 10),
        (a, "api", "API", "degraded", "Slow", 60, 120),
        (b, "feed", "Feed", "down", "x" * 10, 300, 0),
        (off, "x", "Hidden", "ok", None, 300, 0),
    ]:
        db.execute(
            "INSERT INTO extension_status (source_id, key, label, state, detail, ttl_seconds, reported_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, now() - %s * interval '1 second')",
            (source, key, label, state, detail, ttl, age),
        )
    assert client.get("/api/settings/overview/extension-status").status_code == 401
    login(client, "boss")
    snapshot("status", answer(client.get("/api/settings/overview/extension-status")))


def test_points_report(client, db, snapshot):
    make_user(db, "boss", "manager")
    make_user(db, "root", "admin")
    login(client, "boss")
    snapshot("default", answer(client.get("/api/settings/points-report")))
    snapshot("manager put", answer(client.put("/api/settings/points-report", json={"enabled": True})))
    for stored in [{"weekday": 3, "hour": 7}, {"weekday": True, "hour": 0}, {"weekday": 7, "hour": 1},
                   {"weekday": 1.0, "hour": 1}, {"weekday": 2}, [1], "x"]:
        db.execute(
            "INSERT INTO instance_setting (key, value) VALUES ('ops.points_report', %s::jsonb)"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (json.dumps(stored),),
        )
        snapshot(f"stored {stored!r}", answer(client.get("/api/settings/points-report")))
    db.execute("DELETE FROM instance_setting WHERE key = 'ops.points_report'")
    db.execute("INSERT INTO instance_setting (key, value) VALUES ('ops.points_report_last', '\"2026-01-01\"')")

    with client.browser(same_address=False) as root:
        login(root, "root")
        for label, body in {
            "enable": {"enabled": True, "weekday": 4, "hour": 18},
            "defaults": {"enabled": "yes"},
            "disable": {"enabled": False, "weekday": 6, "hour": 23},
            "lax ints": {"enabled": 1, "weekday": "2", "hour": 3.0},
            "bad": {"enabled": "maybe", "weekday": 7, "hour": -1},
            "fraction": {"enabled": True, "hour": 1.5},
            "missing": {},
            "not an object": [1, 2],
        }.items():
            r = root.put("/api/settings/points-report", json=body)
            snapshot(label, answer(r))
            if r.status_code == 200:
                snapshot(f"{label} stored", db.execute(
                    "SELECT key, value FROM instance_setting WHERE key LIKE 'ops.points_report%%' ORDER BY key"
                ).fetchall())
        snapshot("broken json", answer(root.put("/api/settings/points-report", content=b"{",
                                                headers={"Content-Type": "application/json"})))
        snapshot("after", answer(root.get("/api/settings/points-report")))
    snapshot("activity", activity(db))


def add_log(db, at, level, component, logger, message, traceback=None, repeat=1, last=None):
    return db.execute(
        "INSERT INTO log_entry (at, last_at, repeat_count, level, component, logger, message, traceback)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (at, last or at, repeat, level, component, logger, message, traceback),
    ).fetchone()[0]


def test_log_list(client, db, snapshot):
    make_user(db, "boss", "manager")
    make_user(db, "root", "admin")
    rows = [
        ("2026-01-01T00:00:00Z", 30, "web", "enc0re.web", "Slow request 100%"),
        ("2026-01-02T00:00:00Z", 40, "worker", "enc0re.worker", "Task failed", "Traceback: boom_here"),
        ("2026-01-03T00:00:00Z", 50, "worker", "enc0re.worker", "Database down"),
        ("2026-01-04T00:00:00Z", 20, "web", "enc0re.web", "Info line"),
        ("2026-01-05T00:00:00Z", 40, "alpha", "adapter", "Feed 500 error"),
    ]
    for at, level, component, logger, message, *trace in rows:
        add_log(db, at, level, component, logger, message, trace[0] if trace else None,
                last="2026-01-06T00:00:00Z" if component == "alpha" else None, repeat=3 if component == "alpha" else 1)
    login(client, "boss")
    snapshot("manager", answer(client.get("/api/settings/logs")))
    with client.browser(same_address=False) as root:
        login(root, "root")
        snapshot("all", answer(root.get("/api/settings/logs")))

        def ids(params):
            r = root.get("/api/settings/logs", params=params)
            if r.status_code != 200:
                return answer(r)
            body = r.json()
            return [[i["message"], i["level"]] for i in body["items"]], body["next_before_id"] is not None

        for label, params in {
            "error and up": {"level": "error"},
            "critical": {"level": "critical"},
            "component": {"component": "worker"},
            "q message": {"q": "FAILED"},
            "q traceback": {"q": "boom_"},
            "q percent": {"q": "100%"},
            "q underscore": {"q": "_"},
            "since": {"since": "2026-01-03T00:00:00Z"},
            "since naive": {"since": "2026-01-03T00:00:00"},
            "since date": {"since": "2026-01-05"},
            "until": {"until": "2026-01-02T00:00:00+00:00"},
            "until unix": {"until": "1767312000"},
            "limit 2": {"limit": 2},
            "empty filters": {"level": "", "component": "", "q": ""},
        }.items():
            snapshot(label, ids(params))
        page = root.get("/api/settings/logs", params={"limit": 2}).json()
        older = root.get("/api/settings/logs", params={"limit": 2, "before_id": page["next_before_id"]}).json()
        snapshot("older", [i["message"] for i in older["items"]])
        for label, params in {
            "bad level": {"level": "info"},
            "long component": {"component": "x" * 65},
            "long q": {"q": "x" * 101},
            "bad since": {"since": "yesterday"},
            "bad until": {"until": "2026-13-01T00:00:00Z"},
            "before zero": {"before_id": 0},
            "limit zero": {"limit": 0},
            "limit big": {"limit": 201},
            "several": {"level": "x", "limit": "x", "since": "2026-01-01T25:00:00Z"},
        }.items():
            snapshot(label, answer(root.get("/api/settings/logs", params=params)))
        snapshot("components", answer(root.get("/api/settings/logs/components")))


def test_log_config(client, db, snapshot):
    make_user(db, "boss", "manager")
    make_user(db, "root", "admin")
    login(client, "boss")
    snapshot("manager", answer(client.get("/api/settings/logs/config")))
    with client.browser(same_address=False) as root:
        login(root, "root")
        snapshot("default", answer(root.get("/api/settings/logs/config")))
        for label, body in {
            "change": {"retention_days": 30, "max_rows": 2000},
            "same": {"retention_days": 30, "max_rows": 2000},
            "one field": {"retention_days": 7, "max_rows": 2000},
            "low": {"retention_days": 0, "max_rows": 999},
            "high": {"retention_days": 3651, "max_rows": 1_000_001},
            "missing": {"max_rows": 5000},
            "types": {"retention_days": "x", "max_rows": None},
        }.items():
            snapshot(label, answer(root.put("/api/settings/logs/config", json=body)))
        snapshot("after", answer(root.get("/api/settings/logs/config")))
    snapshot("activity", activity(db))


def stored_logs(db):
    return [list(r) for r in db.execute(
        "SELECT level, component, logger, message, traceback, repeat_count, source_id IS NOT NULL,"
        " at <= now() FROM log_entry ORDER BY id")]


def test_log_reports(client, db, snapshot):
    make_source(db, "alpha", TOKEN)
    post = lambda body, **kw: client.post("/api/ingest/v1/logs", json=body, headers=auth(), **kw)  # noqa: E731
    entry = {"level": "error", "at": "2026-01-01T10:00:00Z", "logger": "adapter.feed", "message": "Feed 12 failed"}
    snapshot("one", answer(post({"entries": [entry]})))
    # The same message with another number within a minute folds into the first row.
    snapshot("fold", answer(post({"entries": [
        {**entry, "at": "2026-01-01T10:00:30Z", "message": "Feed 13 failed"},
        {**entry, "at": "2026-01-01T10:05:00Z"},
        {**entry, "level": "WARNING", "at": "2026-01-01 10:05:01.123456789+02:00",
         "message": "token=abcdef password: hunter2 https://u:p@x.io cs_abcdefghijklmnopqrstuvwxyz",
         "traceback": "Authorization: Bearer secret\nline 2"},
        {**entry, "at": "2099-01-01T00:00:00Z", "message": "From the future", "traceback": ""},
        {**entry, "message": "m" * 4100, "logger": "l" * 128},
    ]})))
    snapshot("stored", stored_logs(db))
    for label, body in {
        "not an object": [entry],
        "no entries": {"entries": "x"},
        "empty": {"entries": []},
        "too many": {"entries": [entry] * 101},
        "entry not object": {"entries": [entry, 1]},
        "level": {"entries": [{**entry, "level": "info"}]},
        "at missing": {"entries": [{**entry, "at": None}]},
        "at naive": {"entries": [{**entry, "at": "2026-01-01T10:00:00"}]},
        "at no seconds": {"entries": [{**entry, "at": "2026-01-01T10:00Z"}]},
        "logger empty": {"entries": [{**entry, "logger": ""}]},
        "logger long": {"entries": [{**entry, "logger": "x" * 129}]},
        "message empty": {"entries": [{**entry, "message": ""}]},
        "traceback number": {"entries": [{**entry, "traceback": 5}]},
        "second bad": {"entries": [entry, {**entry, "level": None}]},
    }.items():
        snapshot(label, answer(post(body)))
    snapshot("not json", answer(client.post("/api/ingest/v1/logs", content=b"{", headers=auth())))
    big = json.dumps({"entries": [{**entry, "message": "x" * 300_000}]}).encode()
    snapshot("too big", answer(client.post("/api/ingest/v1/logs", content=big, headers=auth())))
    snapshot("no token", answer(client.post("/api/ingest/v1/logs", json={"entries": [entry]})))
    snapshot("stored after refusals", len(stored_logs(db)))


def test_log_report_hourly_limit(client, db, snapshot):
    source = make_source(db, "alpha", TOKEN)
    db.execute(
        "INSERT INTO log_entry (at, last_at, repeat_count, level, component, source_id, logger, message)"
        " VALUES (now(), now(), 598, 40, 'alpha', %s, 'adapter', 'Old'),"
        " (now(), now(), 50, 30, 'alpha', %s, 'enc0re.ingest', 'Dropped before')",
        (source, source),
    )
    entries = [{"level": "error", "at": "2026-01-01T10:00:00Z", "logger": "adapter", "message": f"Distinct {c}"}
               for c in "abcde"]
    snapshot("partly", answer(client.post("/api/ingest/v1/logs", json={"entries": entries}, headers=auth())))
    snapshot("full", answer(client.post("/api/ingest/v1/logs", json={"entries": entries[:1]}, headers=auth())))
    assert eventually(lambda: db.execute("SELECT count(*) FROM log_entry").fetchone()[0] == 5)
    snapshot("stored", stored_logs(db))
