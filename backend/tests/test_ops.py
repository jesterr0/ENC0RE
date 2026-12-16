# ruff: noqa: F811
"""Operator events (ops.*) and extension status reports."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from enc0re import events, ops
from enc0re.db import session_scope
from enc0re.matching.apply import process_sighting
from enc0re.matching.queue import requeue
from enc0re.models import ExtensionStatus, OutboxEvent
from enc0re.settings import set_setting
from enc0re.worker.status import TaskResult
from tests.conftest import login, make_user
from tests.test_completion import PACK, claim_id, sighting, source  # noqa: F401


def subscribe(*types):
    events.register_consumer("staff", lambda event: None, events=list(types))
    events.ensure_consumers()


def unsubscribe():
    events.unregister_consumer("staff")


def ops_events(db, kind):
    db.expire_all()
    return list(
        db.scalars(select(OutboxEvent).where(OutboxEvent.type == kind).order_by(OutboxEvent.id))
    )


def test_error_reported_once_when_a_task_starts_failing(db):
    subscribe("ops.error")
    try:
        bad = TaskResult(finished_at=datetime.now(UTC), error="RuntimeError. See the log.")
        ok = TaskResult(finished_at=datetime.now(UTC))
        ops.report_task_errors({"t": bad}, {"t": "Task"}, {}, {"t": "Traceback..."})
        ops.report_task_errors({"t": bad}, {"t": "Task"}, {"t": bad.model_dump(mode="json")}, {})
        ops.report_task_errors({"t": ok}, {"t": "Task"}, {"t": bad.model_dump(mode="json")}, {})
        (event,) = ops_events(db, "ops.error")
        assert event.payload["error"] == {
            "origin": "worker",
            "task": "t",
            "label": "Task",
            "message": "RuntimeError. See the log.",
            "traceback": "Traceback...",
        }
    finally:
        unsubscribe()


def test_no_event_without_a_subscriber(db):
    bad = TaskResult(finished_at=datetime.now(UTC), error="x")
    ops.report_task_errors({"t": bad}, {"t": "Task"}, {}, {})
    assert ops_events(db, "ops.error") == []


def test_unresolved_sighting_asks_for_review(db, claim_id):
    subscribe("ops.claim_review")
    try:
        src = source(db)
        sid = sighting(db, src, hours=3)  # inside the tolerance window
        process_sighting(db, sid)
        db.commit()
        # Sent once matching has caught up, not from the match itself.
        assert ops_events(db, "ops.claim_review") == []
        assert ops.send_review_alerts() == 1
        (event,) = ops_events(db, "ops.claim_review")
        assert event.payload["sighting"]["id"] == sid
        assert event.payload["sighting"]["source"] == src.name
        assert event.payload["review"]["reason"] == "tolerance_window"
        assert event.payload["claim"]["id"] == claim_id
    finally:
        unsubscribe()


def test_review_alert_once_per_reason(db, claim_id):
    subscribe("ops.claim_review")
    try:
        sid = sighting(db, source(db), hours=3)
        process_sighting(db, sid)
        db.commit()
        ops.send_review_alerts()
        # A profile save or a reparse matches it again: same reason, no news.
        with session_scope() as s:
            requeue(s, statuses=("unresolved",))
        process_sighting(db, sid)
        db.commit()
        assert ops.send_review_alerts() == 0
        assert len(ops_events(db, "ops.claim_review")) == 1
        # A different reason is news again.
        set_setting(db, "matching.group_tags", [])
        db.commit()
        with session_scope() as s:
            requeue(s, statuses=("unresolved",))
        process_sighting(db, sid)
        db.commit()
        assert ops.send_review_alerts() == 1
        reasons = [e.payload["review"]["reason"] for e in ops_events(db, "ops.claim_review")]
        assert reasons == ["tolerance_window", "group_tags_unset"]
    finally:
        unsubscribe()


def test_a_burst_of_reviews_is_one_summary(db, claim_id):
    subscribe("ops.claim_review", "ops.review_summary")
    try:
        src = source(db)
        n = ops.REVIEW_ALERT_LIMIT + 2
        ids = [sighting(db, src, item=str(i), hours=3) for i in range(n)]
        for sid in ids:
            process_sighting(db, sid)
        db.commit()
        assert ops.send_review_alerts() == n
        assert ops_events(db, "ops.claim_review") == []
        (event,) = ops_events(db, "ops.review_summary")
        summary = event.payload["summary"]
        assert summary["new"] == n and summary["in_review"] == n
        assert summary["reasons"] == {"tolerance_window": n}
        assert summary["sources"] == {src.name: n}
        assert [e["id"] for e in summary["examples"]] == ids[: ops.REVIEW_ALERT_LIMIT]
        assert ops.send_review_alerts() == 0
    finally:
        unsubscribe()


def test_a_burst_without_a_summary_subscriber_is_quiet(db, claim_id):
    subscribe("ops.claim_review")
    try:
        src = source(db)
        for i in range(ops.REVIEW_ALERT_LIMIT + 1):
            process_sighting(db, sighting(db, src, item=str(i), hours=3))
        db.commit()
        ops.send_review_alerts()
        assert ops_events(db, "ops.claim_review") == []
        # Marked as reported: subscribing later doesn't replay the queue.
        assert ops.send_review_alerts() == 0
    finally:
        unsubscribe()


def test_review_mode_source_is_not_news(db, claim_id):
    subscribe("ops.claim_review")
    try:
        sid = sighting(db, source(db, mode="review"))
        process_sighting(db, sid)
        db.commit()
        assert ops.send_review_alerts() == 0
        assert ops_events(db, "ops.claim_review") == []
    finally:
        unsubscribe()


def test_points_report_waits_for_its_slot(db):
    subscribe("ops.points_report")
    try:
        set_setting(db, "contribution.enabled", True)
        make_user(db, "ann")
        now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)  # a Wednesday
        set_setting(db, "ops.points_report", {"weekday": 0, "hour": 9})  # Monday 09:00 UTC
        db.commit()
        ops.send_points_report(now)  # starts the clock
        assert ops_events(db, "ops.points_report") == []
        ops.send_points_report(now + timedelta(days=2))  # Friday: no new slot
        assert ops_events(db, "ops.points_report") == []
        ops.send_points_report(now + timedelta(days=6))  # next Tuesday: Monday passed
        (event,) = ops_events(db, "ops.points_report")
        assert [m["member"] for m in event.payload["report"]["members"]] == ["ann"]
        ops.send_points_report(now + timedelta(days=6, hours=1))  # once per slot
        assert len(ops_events(db, "ops.points_report")) == 1
    finally:
        unsubscribe()


def test_status_report_and_staleness(client, db):
    src = source(db)
    h = {"Authorization": "Bearer tracker", "X-CSRF-Token": ""}
    r = client.post(
        "/api/ingest/v1/status",
        headers=h,
        json={"key": "irc", "label": "LST IRC bot", "state": "ok", "detail": "joined #announce"},
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"key": "irc", "state": "ok"}
    for bad in (
        {"key": "irc", "label": "x", "state": "great"},
        {"key": "", "label": "x", "state": "ok"},
        {"key": "irc", "label": "x", "state": "ok", "ttl_seconds": 1},
        [],
    ):
        assert client.post("/api/ingest/v1/status", headers=h, json=bad).status_code == 422
    assert client.post("/api/ingest/v1/status", json={}).status_code == 401

    make_user(db, "member")
    make_user(db, "manager", role="manager")
    login(client, "member")
    assert client.get("/api/settings/overview/extension-status").status_code == 403
    client.cookies.clear()
    login(client, "manager")
    (row,) = client.get("/api/settings/overview/extension-status").json()
    assert (row["source"], row["key"], row["state"], row["stale"]) == (src.name, "irc", "ok", False)

    db.query(ExtensionStatus).update({"reported_at": datetime.now(UTC) - timedelta(hours=1)})
    db.commit()
    (row,) = client.get("/api/settings/overview/extension-status").json()
    assert (row["state"], row["stale"]) == ("down", True)


def test_points_report_schedule_is_admin_only(client, db):
    make_user(db, "manager", role="manager")
    make_user(db, "admin", role="admin")
    login(client, "manager")
    body = {"enabled": True, "weekday": 0, "hour": 9}
    assert client.get("/api/settings/points-report").json()["enabled"] is False
    assert client.put("/api/settings/points-report", json=body).status_code == 403
    client.cookies.clear()
    login(client, "admin")
    assert client.put("/api/settings/points-report", json=body).json() == body
    assert client.get("/api/settings/points-report").json() == body
