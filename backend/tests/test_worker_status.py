"""The Jobs page reports worker results and restricts them to managers."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import text, update

from enc0re.catalog.sync import SYNC_LOCK_ID
from enc0re.db import get_engine
from enc0re.models import WorkerStatus
from enc0re.worker import main
from enc0re.worker.status import report_heartbeat
from tests.conftest import login, make_user


def test_worker_status_reports_pass_and_heartbeat(client, db, monkeypatch):
    make_user(db, "member")
    make_user(db, "manager", role="manager")
    login(client, "member")
    assert client.get("/api/worker-status").status_code == 403
    client.cookies.clear()
    login(client, "manager")
    initial = client.get("/api/worker-status").json()
    assert not initial["online"]
    assert initial["last_pass_at"] is None
    assert len(initial["tasks"]) == 6
    assert all(task["last_run"] is None for task in initial["tasks"])

    def fail():
        raise RuntimeError("raw details stay in the worker log")

    monkeypatch.setattr(main, "match_requests", fail)
    monkeypatch.setattr(main, "match_sightings", lambda: "Failed to match 2 sightings.")
    monkeypatch.setattr(main, "catalog_refresh_due", lambda: False)
    main.run_once()
    report_heartbeat()
    latest = client.get("/api/worker-status").json()
    tasks = {task["key"]: task["last_run"] for task in latest["tasks"]}
    assert latest["online"]
    assert latest["last_pass_at"]
    assert tasks["release-matching"]["error"] == "Failed to match 2 sightings."
    assert tasks["request-matching"]["error"] == "RuntimeError. See the worker log for details."
    assert tasks["contribution"]["error"] is None
    assert tasks["contribution"]["finished_at"]

    db.execute(update(WorkerStatus).values(heartbeat_at=datetime.now(UTC) - timedelta(minutes=2)))
    db.commit()
    stale = client.get("/api/worker-status").json()
    assert not stale["online"]
    assert stale["tasks"] == latest["tasks"]


def test_catalog_reports_when_refresh_holds_the_lock(client, db):
    make_user(db, "manager", role="manager")
    login(client, "manager")
    queued = client.post("/api/catalog/refresh")
    assert queued.status_code == 202
    assert queued.json()["requested_at"]
    assert not queued.json()["running"]

    with get_engine().connect() as runner:
        try:
            runner.execute(text("SELECT pg_advisory_lock(:key)"), {"key": SYNC_LOCK_ID})
            assert client.get("/api/catalog/status").json()["running"]
        finally:
            runner.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SYNC_LOCK_ID})
    assert not client.get("/api/catalog/status").json()["running"]
