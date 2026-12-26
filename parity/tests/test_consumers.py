"""Completion consumer contract 2.0: consumers poll the core with a token.

The Python core delivered events in process (contract 1.x) and has none of
this, so these tests run against the Rust core only and assert directly
instead of comparing snapshots.
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from conftest import login, make_user, run_task


def event(db, event_type="claim.completed", created="now()"):
    """Write one event as the core would; returns its id."""
    event_id = str(uuid.uuid4())
    payload = {"event_id": event_id, "type": event_type, "version": 1, "occurred_at": "2026-12-01T20:15:00+00:00"}
    db.execute(f"INSERT INTO outbox_event (id, type, version, payload, created_at)"
               f" VALUES (%s, %s, 1, %s::jsonb, {created})", (event_id, event_type, json.dumps(payload)))
    return event_id


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin(client, db):
    make_user(db, "root", "admin")
    login(client, "root")
    return client


def create(admin, name="chat", events=("claim.completed", "claim.created"), label="Chat room"):
    r = admin.post("/api/consumers", json={"name": name, "label": label, "events": list(events)})
    assert r.status_code == 201, r.text
    return r.json()


def test_register_validate_and_describe(admin, db, base_url):
    bad = admin.post("/api/consumers", json={"name": "Bad_Name", "label": "  ", "events": []})
    assert bad.status_code == 422
    assert [e["loc"] for e in bad.json()["detail"]] == [["body", "name"], ["body", "label"], ["body", "events"]]
    bad = admin.post("/api/consumers", json={"name": "x", "label": "X",
                                             "events": ["claim.completed", "nope", "claim.completed"]})
    assert [e["loc"] for e in bad.json()["detail"]] == [["body", "events", "1"], ["body", "events", "2"]]

    created = create(admin, events=["ops.error", "claim.created"])
    token = created["token"]
    assert token.startswith("cc_")
    assert created["events"] == ["claim.created", "ops.error"]  # contract order
    assert created["has_token"] and created["enabled"]
    assert admin.post("/api/consumers", json={"name": "chat", "label": "Again", "events": ["claim.created"]}
                      ).status_code == 409

    with httpx.Client(base_url=base_url) as c:
        me = c.get("/api/consumer/v2/consumer", headers=bearer(token)).json()
        assert me == {"name": "chat", "label": "Chat room", "enabled": True,
                      "events": ["claim.created", "ops.error"], "contracts": ["2.0", "2.1"], "lease_seconds": 300}
        for headers in ({}, bearer("cc_wrong"), {"Authorization": token}):
            r = c.get("/api/consumer/v2/events", headers=headers)
            assert r.status_code == 401
            assert r.json()["detail"]["code"] == "bad_token"

    assert [r[0] for r in db.execute("SELECT action FROM activity_entry")] == ["consumer.created"]


def test_member_and_manager_cannot_change_consumers(client, db):
    make_user(db, "mod", "manager")
    login(client, "mod")
    assert client.get("/api/consumers").status_code == 200
    r = client.post("/api/consumers", json={"name": "c", "label": "C", "events": ["claim.created"]})
    assert r.status_code == 403


def test_lease_ack_retry_and_exhaust(admin, db, base_url):
    before = event(db, created="now() - interval '1 hour'")  # before the stream starts
    token = create(admin)["token"]
    first = event(db, created="now() + interval '1 second'")
    second = event(db, "claim.created", created="now() + interval '2 seconds'")
    event(db, "tool.released")  # not named
    c = httpx.Client(base_url=base_url, headers=bearer(token))

    got = c.get("/api/consumer/v2/events", params={"limit": 1}).json()
    assert got["lease_seconds"] == 300
    assert [e["event_id"] for e in got["events"]] == [first]
    assert [e["event_id"] for e in c.get("/api/consumer/v2/events").json()["events"]] == [second]
    assert c.get("/api/consumer/v2/events").json()["events"] == []  # both leased

    unknown = str(uuid.uuid4())
    r = c.post("/api/consumer/v2/acks", json={"delivered": [first, unknown],
                                              "failed": [{"event_id": second, "error": "Chat is down."}]})
    assert r.json() == {"delivered": 1, "failed": 1, "ignored": [unknown]}
    rows = {str(e): rest for e, *rest in db.execute(
        "SELECT event_id, status, attempts, last_error, round(extract(epoch FROM next_attempt_at - now()))"
        " FROM outbox_delivery")}
    assert rows[first][:2] == ["delivered", 1]
    assert rows[second][:3] == ["pending", 1, "Chat is down."]
    assert 25 <= rows[second][3] <= 30
    assert before not in rows
    assert c.post("/api/consumer/v2/acks", json={"delivered": [first]}).json()["ignored"] == [first]

    # Its retry comes due; a lease that runs out hands it out again.
    db.execute("UPDATE outbox_delivery SET next_attempt_at = now() - interval '1 second'")
    assert [e["event_id"] for e in c.get("/api/consumer/v2/events").json()["events"]] == [second]
    db.execute("UPDATE outbox_delivery SET next_attempt_at = now() - interval '1 second' WHERE status = 'pending'")
    assert [e["event_id"] for e in c.get("/api/consumer/v2/events").json()["events"]] == [second]
    assert db.execute("SELECT attempts FROM outbox_delivery WHERE status = 'pending'").fetchone()[0] == 3

    # The last attempt goes unanswered: the delivery fails, managers see it.
    db.execute("UPDATE outbox_delivery SET attempts = 20, next_attempt_at = now() - interval '1 second'"
               " WHERE status = 'pending'")
    assert c.get("/api/consumer/v2/events").json()["events"] == []
    assert db.execute("SELECT status, last_error FROM outbox_delivery WHERE event_id = %s", (second,)).fetchone() \
        == ("failed", "No acknowledgement after the last attempt.")
    listed = admin.get("/api/consumers").json()[0]
    assert (listed["delivered"], listed["pending"], listed["failed"]) == (1, 0, 1)
    assert listed["last_error"] == "Chat is down."
    assert listed["last_poll_at"] and listed["last_success_at"]
    # A late acknowledgement still counts: the consumer did deliver it.
    assert c.post("/api/consumer/v2/acks", json={"delivered": [second]}).json()["delivered"] == 1


def test_failure_after_last_attempt_fails(admin, db, base_url):
    token = create(admin)["token"]
    only = event(db, created="now() + interval '1 second'")
    c = httpx.Client(base_url=base_url, headers=bearer(token))
    c.get("/api/consumer/v2/events")
    db.execute("UPDATE outbox_delivery SET attempts = 20")
    c.post("/api/consumer/v2/acks", json={"failed": [{"event_id": only, "error": "Gave up."}]})
    assert db.execute("SELECT status, last_error FROM outbox_delivery").fetchone() == ("failed", "Gave up.")


def test_invalid_requests(admin, base_url):
    token = create(admin)["token"]
    c = httpx.Client(base_url=base_url, headers=bearer(token))
    for limit in ("0", "101", "x"):
        r = c.get("/api/consumer/v2/events", params={"limit": limit})
        assert r.status_code == 422
        assert r.json()["detail"]["code"] == "invalid_query"
    r = c.post("/api/consumer/v2/acks", content=b"{nope")
    assert r.status_code == 422
    assert r.json()["detail"] == {"code": "invalid_ack", "message": "The body is not JSON.", "errors": []}
    r = c.post("/api/consumer/v2/acks", json={"delivered": ["x"], "failed": [{"event_id": str(uuid.uuid4())}]})
    assert [e["field"] for e in r.json()["detail"]["errors"]] == ["delivered.0", "failed.0.error"]
    assert c.post("/api/consumer/v2/acks", content=b"x" * (256 * 1024 + 1)).status_code == 413


def test_disable_edit_rotate_delete(admin, db, base_url):
    token = create(admin)["token"]
    r = admin.patch("/api/consumers/chat", json={"enabled": False, "label": "Staff chat",
                                                 "events": ["ops.error"]})
    assert r.status_code == 200
    assert (r.json()["enabled"], r.json()["label"], r.json()["events"]) == (False, "Staff chat", ["ops.error"])
    c = httpx.Client(base_url=base_url)
    r = c.get("/api/consumer/v2/events", headers=bearer(token))
    assert (r.status_code, r.json()["detail"]["code"]) == (403, "consumer_disabled")
    # While it is paused its events wait; they go out once it is enabled again.
    waiting = event(db, "ops.error", created="now() + interval '1 second'")
    admin.patch("/api/consumers/chat", json={"enabled": True})

    rotated = admin.post("/api/consumers/chat/rotate-token").json()["token"]
    assert c.get("/api/consumer/v2/events", headers=bearer(token)).status_code == 401
    got = c.get("/api/consumer/v2/events", headers=bearer(rotated)).json()["events"]
    assert [e["event_id"] for e in got] == [waiting]

    assert admin.patch("/api/consumers/nope", json={"enabled": False}).status_code == 404
    assert admin.delete("/api/consumers/chat").status_code == 204
    assert admin.get("/api/consumers").json() == []
    assert c.get("/api/consumer/v2/consumer", headers=bearer(rotated)).status_code == 401
    assert db.execute("SELECT count(*) FROM outbox_delivery").fetchone()[0] == 0
    actions = [r[0] for r in db.execute("SELECT action FROM activity_entry ORDER BY id")]
    assert actions == ["consumer.created", "consumer.edited", "consumer.edited", "consumer.token_rotated",
                       "consumer.deleted"]
    changes = db.execute("SELECT details FROM activity_entry WHERE action = 'consumer.edited' ORDER BY id"
                         ).fetchone()[0]["changes"]
    assert set(changes) == {"label", "enabled", "events"}


def test_carried_over_consumer_needs_a_token(admin, db):
    db.execute("INSERT INTO consumer (name) VALUES ('old')")
    listed = admin.get("/api/consumers").json()
    assert [(c["name"], c["label"], c["has_token"]) for c in listed] == [("old", "old", False)]
    assert admin.post("/api/consumers/old/rotate-token").json()["has_token"] is True


def test_worker_queues_events_for_enabled_consumers(admin, db):
    create(admin)
    create(admin, name="paused", events=["claim.completed"])
    admin.patch("/api/consumers/paused", json={"enabled": False})
    event(db, created="now() + interval '1 second'")
    run_task("event-delivery")
    assert [r[0] for r in db.execute("SELECT consumer FROM outbox_delivery")] == ["chat"]
    db.execute("UPDATE outbox_delivery SET attempts = 20, next_attempt_at = now() - interval '1 second'")
    run_task("consumers")
    assert db.execute("SELECT status FROM outbox_delivery").fetchone()[0] == "failed"


def test_reference_consumer_against_the_core(admin, db, base_url, tmp_path, monkeypatch):
    """The reference adapter's consumer (adapters/reference, standard library
    only) runs its pass against this core, as the test kit's fake core runs it."""
    import sys

    from conftest import ROOT

    monkeypatch.syspath_prepend(str(ROOT / "adapters" / "reference" / "src"))
    sys.modules.pop("enc0re_reference_adapter.consumer", None)
    from enc0re_reference_adapter.consumer import ConsumerCore, poll_once

    out = tmp_path / "events.jsonl"
    monkeypatch.setenv("ENC0RE_REFERENCE_EVENTS_FILE", str(out))
    token = create(admin)["token"]
    ids = [event(db, created=f"now() + interval '{n} seconds'") for n in range(1, 4)]
    core = ConsumerCore(base_url, token)
    assert core.consumer()["contracts"] == ["2.0", "2.1"]
    result = poll_once(core)
    assert (result.delivered, result.failed) == (3, 0)
    assert [json.loads(line)["event_id"] for line in out.read_text().splitlines()] == ids
    assert [r[0] for r in db.execute("SELECT DISTINCT status FROM outbox_delivery")] == ["delivered"]

    # A handler that raises: the event is acknowledged as failed, with the reason.
    failing = event(db, created="now() + interval '5 seconds'")

    def broken(e):
        raise OSError("disk full")

    assert poll_once(core, broken).failed == 1
    assert db.execute("SELECT status, last_error FROM outbox_delivery WHERE event_id = %s", (failing,)
                      ).fetchone() == ("pending", "OSError: disk full")


def test_status_reports(admin, db, base_url):
    token = create(admin)["token"]
    c = httpx.Client(base_url=base_url, headers=bearer(token))
    r = c.post("/api/consumer/v2/status", json={"key": "webhook", "label": "Chat webhook", "state": "degraded",
                                                 "detail": "Slow", "ttl_seconds": 120})
    assert (r.status_code, r.json()) == (200, {"key": "webhook", "state": "degraded"})
    # A second report on the same key replaces the first.
    c.post("/api/consumer/v2/status", json={"key": "webhook", "label": "Chat webhook", "state": "ok"})
    listed = admin.get("/api/settings/overview/extension-status").json()
    assert [(s["kind"], s["source"], s["source_label"], s["key"], s["state"], s["detail"]) for s in listed] == [
        ("consumer", "chat", "Chat room", "webhook", "ok", None)]

    r = c.post("/api/consumer/v2/status", json={"key": "webhook", "label": "x", "state": "fine"})
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "invalid_status")
    assert r.json()["detail"]["message"] == "'state' must be one of ok, degraded, down."
    r = c.post("/api/consumer/v2/status", content=b"{")
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "invalid_status")
    assert c.post("/api/consumer/v2/status", content=b"x" * (64 * 1024 + 1)).status_code == 413
    assert httpx.post(f"{base_url}/api/consumer/v2/status", json={}).status_code == 401

    # As a source's, a paused consumer's reports are stored but not shown.
    admin.patch("/api/consumers/chat", json={"enabled": False})
    r = c.post("/api/consumer/v2/status", json={"key": "webhook", "label": "Chat webhook", "state": "down"})
    assert r.status_code == 200
    assert admin.get("/api/settings/overview/extension-status").json() == []
    # Deleting the consumer deletes its reports.
    assert admin.delete("/api/consumers/chat").status_code == 204
    assert db.execute("SELECT count(*) FROM extension_status").fetchone()[0] == 0


def test_log_reports(admin, db, base_url):
    token = create(admin)["token"]
    c = httpx.Client(base_url=base_url, headers=bearer(token))
    entry = {"level": "error", "at": "2026-01-01T10:00:00Z", "logger": "announcer",
             "message": "Webhook answered 502, token=abcdef"}
    r = c.post("/api/consumer/v2/logs", json={"entries": [entry, {**entry, "level": "warning"}]})
    assert (r.status_code, r.json()) == (200, {"stored": 2, "dropped": 0})
    rows = db.execute("SELECT component, consumer, source_id, logger, message FROM log_entry ORDER BY id").fetchall()
    assert rows == [("chat", "chat", None, "announcer", "Webhook answered 502, token=[redacted]")] * 2
    # Settings → Logs lists them under the consumer's name.
    assert admin.get("/api/settings/logs/components").json() == ["chat"]

    r = c.post("/api/consumer/v2/logs", json={"entries": [{**entry, "level": "info"}]})
    assert (r.status_code, r.json()["detail"]["code"]) == (422, "invalid_logs")
    assert c.post("/api/consumer/v2/logs", content=b"x" * (256 * 1024 + 1)).status_code == 413

    # At most 600 entries an hour per consumer, as for a source.
    db.execute("UPDATE log_entry SET repeat_count = 300, last_at = now()")
    r = c.post("/api/consumer/v2/logs", json={"entries": [{**entry, "message": f"m{i}"} for i in range(3)]})
    assert r.json() == {"stored": 0, "dropped": 3}

    assert admin.delete("/api/consumers/chat").status_code == 204
    assert db.execute("SELECT count(*) FROM log_entry WHERE consumer IS NOT NULL").fetchone()[0] == 0
