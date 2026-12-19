"""The core worker (from backend/tests/test_worker.py, test_claiming.py's expiry
tests, test_ops.py and test_logs.py): each core task run once, then the loop
itself with its heartbeat, status, manager requests and stored log lines."""

import os
import re
import signal
import subprocess
import time

import pytest

from conftest import ROOT, command, eventually, make_user, run_task, server_env, set_setting


def rows(db, sql, *args):
    return [list(r) for r in db.execute(sql, args)]


def events(db, kind):
    """Outbox payloads of one type, ordered by content (ids are UUIDs)."""
    found = [r[0] for r in db.execute("SELECT payload FROM outbox_event WHERE type = %s", (kind,))]
    for p in found:
        p.pop("event_id", None)
    return sorted(found, key=repr)


def claim(db, member, tmdb, expires, *, state="active", reminded=False):
    return db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, state, expires_at,"
        " reminded_at) VALUES (%s, 'movie', %s, 'res=1080p', %s, %s, now() + %s::interval,"
        " CASE WHEN %s THEN now() END) RETURNING id",
        (member, tmdb, f"Title {tmdb}", state, expires, reminded)).fetchone()[0]


# ---------------------------------------------------------------- claim expiry


def test_claim_expiry(db, snapshot):
    ann = make_user(db, "ann")
    bob = make_user(db, "bob")
    db.execute("INSERT INTO consumer (name) VALUES ('c')")
    db.execute("INSERT INTO consumer_subscription (consumer, event_type) VALUES ('c', 'claim.expired')")
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title, release_date) VALUES"
               " ('movie', 1, 'Overdue', '2020-05-01'), ('movie', 2, 'Soon', NULL)")
    ids = {
        "overdue": claim(db, ann, 1, "-1 hour"),
        "soon": claim(db, bob, 2, "2 days"),
        "soon, reminded": claim(db, bob, 3, "1 day", reminded=True),
        "later": claim(db, ann, 4, "10 days"),
        "overdue, canceled": claim(db, ann, 5, "-1 hour", state="canceled"),
    }
    db.execute("UPDATE claim SET completion_requested_at = now(), completion_request_reason = 'done'"
               " WHERE id = %s", (ids["overdue"],))
    run_task("claim-expiry")
    names = {v: k for k, v in ids.items()}

    def claims():
        return [[names[r[0]], r[1], r[2] is not None, r[3], r[4] is not None, r[5]] for r in db.execute(
            "SELECT id, state, closed_at, close_reason, reminded_at, completion_request_reason"
            " FROM claim ORDER BY id")]

    snapshot("claims", claims())
    snapshot("claim events", [[names[r[0]], r[1], r[2]] for r in db.execute(
        "SELECT claim_id, kind, expires_at IS NOT NULL FROM claim_event ORDER BY id")])
    # The reminder names the deadline, which moves with the clock.
    snapshot("notices", [[r[0], r[1], r[2], re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "<when>", r[3])]
                         for r in db.execute(
        "SELECT u.username, n.kind, n.title, n.message FROM inbox_notice n"
        " JOIN app_user u ON u.id = n.recipient_id ORDER BY n.id")])
    snapshot("events", events(db, "claim.expired"))

    # A second run changes nothing; a reminder window of 0 sends none.
    db.execute("UPDATE claim SET reminded_at = NULL WHERE id = %s", (ids["later"],))
    set_setting(db, "claims.reminder_days", 0)
    db.execute("UPDATE claim SET expires_at = now() + interval '1 hour' WHERE id = %s", (ids["later"],))
    run_task("claim-expiry")
    snapshot("again", claims())
    snapshot("notice count", db.execute("SELECT count(*) FROM inbox_notice").fetchone()[0])


# ---------------------------------------------------------------- contribution


@pytest.fixture
def members(db):
    ids = {name: make_user(db, name) for name in ("ann", "bob", "cat", "dee")}
    db.execute("UPDATE app_user SET created_at = now() - interval '200 days' WHERE username <> 'cat'")
    for name, points, days in [("ann", 6, 5), ("bob", 2, 3), ("dee", 6, 28)]:
        db.execute("INSERT INTO contribution_entry (member_id, kind, points, earned_at, reason, category)"
                   " VALUES (%s, 'adjustment', %s, now() - make_interval(days => %s), 'x', 'bonus')",
                   (ids[name], points, days))
    return ids


def standings(db):
    return rows(db, "SELECT u.username, s.status, s.notice_dismissed, s.since IS NOT NULL"
                    " FROM contribution_standing s JOIN app_user u ON u.id = s.member_id ORDER BY u.username")


def test_contribution_standings(db, members, snapshot):
    run_task("contribution")
    snapshot("disabled", standings(db))
    set_setting(db, "contribution.enabled", True)
    set_setting(db, "contribution.window_days", 30)
    set_setting(db, "contribution.warning_days", 5)
    set_setting(db, "contribution.minimum", 5)
    db.execute("INSERT INTO contribution_standing (member_id, status, notice_dismissed, since)"
               " VALUES (%s, 'below', true, now() - interval '9 days'), (%s, 'on_track', true, now() - interval '9 days'),"
               " (%s, 'at_risk', true, now() - interval '9 days')",
               (members["ann"], members["bob"], members["dee"]))
    run_task("contribution")
    snapshot("enabled", standings(db))
    snapshot("unchanged since kept", db.execute(
        "SELECT since < now() - interval '1 day' FROM contribution_standing WHERE member_id = %s",
        (members["dee"],)).fetchone()[0])


# ---------------------------------------------------------------- points report


def test_points_report(db, members, snapshot):
    set_setting(db, "contribution.enabled", True)
    set_setting(db, "contribution.window_days", 30)
    set_setting(db, "contribution.warning_days", 5)
    set_setting(db, "contribution.minimum", 5)
    db.execute("INSERT INTO consumer (name) VALUES ('ops')")
    db.execute("INSERT INTO consumer_subscription (consumer, event_type) VALUES ('ops', 'ops.points_report')")
    # bob's minimum comes from a label (a float); the others' from the setting as stored.
    db.execute("INSERT INTO member_label (slug, name, color, position, min_points) VALUES ('low', 'Low', '#aabbcc', 1, 2)")
    db.execute("INSERT INTO member_label (slug, name, color, position, exempt) VALUES ('vip', 'VIP', '#aabbcc', 2, true)")
    db.execute("INSERT INTO member_label_assignment (user_id, label_id) SELECT %s, id FROM member_label WHERE slug = 'low'",
               (members["bob"],))
    db.execute("INSERT INTO member_label_assignment (user_id, label_id) SELECT %s, id FROM member_label WHERE slug = 'vip'",
               (members["cat"],))

    def last():
        return db.execute("SELECT value FROM instance_setting WHERE key = 'ops.points_report_last'").fetchone()

    run_task("points-report")
    snapshot("not configured", [last(), events(db, "ops.points_report")])
    set_setting(db, "ops.points_report", {"weekday": 9, "hour": 3})
    run_task("points-report")
    snapshot("invalid config", [last(), events(db, "ops.points_report")])

    set_setting(db, "ops.points_report", {"weekday": 0, "hour": 0})
    run_task("points-report")
    snapshot("first check starts the clock", [last() is not None, events(db, "ops.points_report")])
    run_task("points-report")
    snapshot("not due", events(db, "ops.points_report"))

    set_setting(db, "ops.points_report_last", "2020-01-01T00:00:00+00:00")
    run_task("points-report")
    found = events(db, "ops.points_report")
    snapshot("sent", found)
    snapshot("last moved", last()[0] != "2020-01-01T00:00:00+00:00")

    # Without a subscriber the slot still counts as sent.
    db.execute("DELETE FROM consumer_subscription")
    set_setting(db, "ops.points_report_last", "2020-01-01T00:00:00+00:00")
    run_task("points-report")
    snapshot("no subscriber", [len(events(db, "ops.points_report")), last()[0] != "2020-01-01T00:00:00+00:00"])

    set_setting(db, "contribution.enabled", False)
    set_setting(db, "ops.points_report_last", "2020-01-01T00:00:00+00:00")
    run_task("points-report")
    snapshot("contribution off", last()[0])


# ---------------------------------------------------------------- log retention


def test_log_retention(db, snapshot):
    def entry(message, days):
        db.execute("INSERT INTO log_entry (at, last_at, level, component, logger, message)"
                   " VALUES (now() - make_interval(days => %s), now() - make_interval(days => %s), 30, 'web', 'x', %s)",
                   (days, days, message))

    for i, days in enumerate([40, 31, 29, 2, 1, 0]):
        entry(f"m{i}", days)
    run_task("log-retention")
    snapshot("default 30 days", rows(db, "SELECT message FROM log_entry ORDER BY id"))
    set_setting(db, "logs.retention_days", 1)
    set_setting(db, "logs.max_rows", 1)
    entry("m6", 0)
    run_task("log-retention")
    snapshot("one day, one row", rows(db, "SELECT message FROM log_entry ORDER BY id"))


# ---------------------------------------------------------------- the loop


@pytest.fixture
def worker(db):
    """Start the core's worker polling every second; stop it with SIGTERM."""
    procs = []

    def start(**env):
        environment = {**server_env(0), "ENC0RE_WORKER_POLL_SECONDS": "1", "ENC0RE_CATALOG_DATABASE_URL": "",
                       "ENC0RE_LOG_LEVEL": "INFO", **env}
        proc = subprocess.Popen([*command("worker", "--no-migrate")], env=environment, cwd=ROOT / "parity",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        procs.append(proc)
        return proc

    def stop(proc):
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=30)
        return proc.returncode, out

    yield start, stop
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def status(db):
    return db.execute("SELECT heartbeat_at, last_pass_at, tasks, requests FROM worker_status WHERE id = 1").fetchone()


def test_worker_loop(db, worker, snapshot):
    start, stop = worker
    proc = start()
    assert eventually(lambda: (s := status(db)) is not None and s[1] is not None, 60), proc
    heartbeat, last_pass, tasks, requests = status(db)
    assert heartbeat is not None
    snapshot("tasks", {k: {"error": v["error"], "finished_at": bool(re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{6})?Z", v["finished_at"]))} for k, v in tasks.items()})
    snapshot("task order", list(tasks))
    snapshot("requests", requests)

    # A manager's request is answered between passes and cleared.
    db.execute("UPDATE worker_status SET requests = jsonb_build_object('contribution', '2026-01-01T00:00:00+00:00')")
    assert eventually(lambda: status(db)[3] == {}, 30)

    passes = status(db)[1]
    assert eventually(lambda: status(db)[1] > passes, 30)

    code, out = stop(proc)
    snapshot("exit code", code)
    assert "worker stopped" in out
    # The startup warning is stored as the worker's own log line.
    snapshot("stored log lines", rows(db, "SELECT level, component, logger, message, repeat_count, source_id"
                                          " FROM log_entry ORDER BY id"))


def test_worker_reports_task_errors(db, worker, snapshot):
    """A failing task is stored with a generic message and reported once as `ops.error`."""
    db.execute("INSERT INTO consumer (name) VALUES ('ops')")
    db.execute("INSERT INTO consumer_subscription (consumer, event_type) VALUES ('ops', 'ops.error')")
    # Expiry fails while claim_event refuses inserts.
    db.execute("CREATE OR REPLACE FUNCTION parity_refuse() RETURNS trigger LANGUAGE plpgsql AS"
               " $$BEGIN RAISE EXCEPTION 'refused by the test'; END$$")
    db.execute("CREATE TRIGGER parity_refuse BEFORE INSERT ON claim_event FOR EACH ROW EXECUTE FUNCTION parity_refuse()")
    try:
        ann = make_user(db, "ann")
        claim(db, ann, 1, "-1 hour")
        start, stop = worker
        proc = start()
        assert eventually(lambda: (s := status(db)) is not None and s[1] is not None, 60), proc
        passes = status(db)[1]
        assert eventually(lambda: status(db)[1] > passes, 30)
        code, _ = stop(proc)
        error = status(db)[2]["claim-expiry"]["error"]
        snapshot("stored error", re.sub(r"^\w+\.", "<Exception>.", error))
        found = events(db, "ops.error")
        for e in found:
            e["error"]["message"] = re.sub(r"^\w+\.", "<Exception>.", e["error"]["message"])
            e["error"]["traceback"] = e["error"]["traceback"] is not None and "refused by the test" in e["error"]["traceback"]
        snapshot("events", found)
        snapshot("stored log lines", rows(db, "SELECT level, component, logger"
                                              " FROM log_entry WHERE message LIKE 'expire_claims failed%%' ORDER BY id"))
    finally:
        db.execute("DROP TRIGGER IF EXISTS parity_refuse ON claim_event")
        db.execute("DROP FUNCTION IF EXISTS parity_refuse()")
