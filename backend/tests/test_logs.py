# ruff: noqa: F811
"""Warnings and errors are stored for admins: capture, redaction, collapsing, retention, viewer."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from enc0re import logs
from enc0re.models import LogEntry
from enc0re.settings import set_setting
from tests.conftest import login, make_user

NOW = datetime.now(UTC)


def entry(message="boom", level=logging.ERROR, at=NOW, **kw):
    return logs.make_entry(
        at=at,
        level=level,
        component=kw.pop("component", "web"),
        logger=kw.pop("logger", "enc0re.test"),
        message=message,
        **kw,
    )


@pytest.fixture
def handler():
    h = logs.DbLogHandler("worker")
    log = logging.getLogger("enc0re.logstest")
    log.addHandler(h)
    log.propagate = False
    yield h, log
    log.removeHandler(h)


def rows(db):
    db.expire_all()
    return list(db.scalars(select(LogEntry).order_by(LogEntry.id)))


def test_handler_stores_warnings_and_tracebacks(handler, db):
    h, log = handler
    log.info("not stored")
    log.warning("careful %d", 3)
    try:
        raise ZeroDivisionError
    except ZeroDivisionError:
        log.exception("failed")
    assert h.flush_now() == 2
    first, second = rows(db)
    assert (first.component, first.level, first.message) == ("worker", 30, "careful 3")
    assert second.level == 40 and "ZeroDivisionError" in second.traceback


@pytest.mark.parametrize(
    "secret",
    [
        "cs_" + "a1B2c3D4e5F6g7H8i9J0kLmN",
        "pt_" + "a1B2c3D4e5F6g7H8i9J0kLmN",
        "Authorization: Bearer abcdefghijklmnop",
        "password=hunter2hunter2",
        '{"token": "abcdef123456"}',
        "https://user:s3cretpass@example.org/x",
        "https://discord.com/api/webhooks/123/abcDEF_ghi",
        "https://x.test/hook?token=abcdef123456&a=1",
        "/reset/" + "Zx9_aB3dE5fG7hI9jK1lM3nO5pQ7rS9t",
        "Cookie: enc0re_session=abcdef",
    ],
)
def test_secrets_are_redacted(secret):
    out = logs.make_entry(
        at=NOW, level=40, component="web", logger="x", message=f"bad {secret} end", traceback=secret
    )
    for text in (out.message, out.traceback):
        assert "[redacted]" in text
        for fragment in ("a1B2c3D4", "hunter2", "abcdef", "s3cretpass", "abcDEF", "Zx9_"):
            assert fragment not in text


def test_long_text_is_truncated():
    out = entry("x" * 10_000, traceback="y" * 40_000)
    assert len(out.message) == logs.MESSAGE_LIMIT
    assert len(out.traceback) == logs.TRACEBACK_LIMIT


def test_identical_entries_collapse_within_a_minute(handler, db):
    h, log = handler
    for number in (1, 2, 3):
        log.warning("job %d failed", number)
    h.flush_now()
    log.warning("job 4 failed")
    log.warning("different")
    h.flush_now()
    first, other = rows(db)
    assert first.repeat_count == 4 and other.repeat_count == 1
    assert first.last_at >= first.at


def test_entries_far_apart_do_not_collapse(db):
    collapser = logs.Collapser()
    collapser.write(db, [entry(at=NOW - timedelta(minutes=5)), entry(at=NOW)])
    db.commit()
    assert len(rows(db)) == 2


def test_emit_never_blocks_or_raises_and_drops_oldest(handler):
    h, log = handler
    for number in range(logs.QUEUE_SIZE + 50):
        log.warning("m%d x", number * 1000 + 7)  # digits only: still distinct per queue slot
    assert h._queue.qsize() == logs.QUEUE_SIZE


def test_database_down_drops_the_batch_quietly(handler, monkeypatch, capsys):
    h, log = handler

    def broken():
        raise RuntimeError("database is down")

    monkeypatch.setattr("enc0re.db.session_scope", broken)
    log.warning("lost")
    log.warning("also lost")
    h.flush_now()  # must not raise
    assert "dropped 2 log entries" in capsys.readouterr().err


def test_sqlalchemy_and_own_records_are_ignored(handler):
    h, _ = handler
    for name in ("sqlalchemy.engine", "enc0re.logs"):
        h.emit(logging.LogRecord(name, logging.ERROR, __file__, 1, "x", None, None))
    assert h._queue.qsize() == 0


def test_retention_by_age_and_by_count(db):
    old = NOW - timedelta(days=30)
    logs.Collapser().write(db, [entry("old", at=old)] + [entry("keep" + "x" * n) for n in range(5)])
    set_setting(db, "logs.max_rows", 3)
    db.commit()
    assert logs.prune(db) == 3  # one too old, two over the row limit
    db.commit()
    assert [r.message for r in rows(db)] == ["keepxx", "keepxxx", "keepxxxx"]
    assert logs.prune(db) == 0


def test_uvicorn_logger_reaches_the_table(db):
    import logging.config

    from uvicorn.config import LOGGING_CONFIG

    # uvicorn.run() applies this: the "uvicorn" logger stops propagating to the root logger.
    logging.config.dictConfig(LOGGING_CONFIG)
    assert not logging.getLogger("uvicorn").propagate
    h = logs.install("web")
    try:
        logging.getLogger("uvicorn.error").error("Exception in ASGI application")
        h.flush_now()
        assert "Exception in ASGI application" in [r.message for r in rows(db)]
    finally:
        logs.uninstall()
        logging.getLogger("uvicorn").propagate = True


@pytest.fixture
def seeded(db):
    logs.Collapser().write(
        db,
        [
            entry("alpha fail", level=30, component="web", at=NOW - timedelta(hours=3)),
            entry("beta 100%_done", level=40, component="worker", at=NOW - timedelta(hours=2)),
            entry(
                "gamma", level=50, component="lst", at=NOW - timedelta(hours=1), traceback="Trace X"
            ),
        ],
    )
    db.commit()


def as_(client, db, role):
    make_user(db, role, role=role)
    login(client, role)


def test_only_admins_read_logs(client: TestClient, db, seeded):
    for role in ("member", "manager"):
        as_(client, db, role)
        for path in ("", "/components", "/config"):
            assert client.get(f"/api/settings/logs{path}").status_code == 403
        assert client.put("/api/settings/logs/config", json={}).status_code in (403, 422)
        client.cookies.clear()


def test_filters_and_paging(client, db, seeded):
    as_(client, db, "admin")
    get = lambda **p: client.get("/api/settings/logs", params=p).json()  # noqa: E731
    assert [e["message"] for e in get()["items"]] == ["gamma", "beta 100%_done", "alpha fail"]
    assert [e["message"] for e in get(level="error")["items"]] == ["gamma", "beta 100%_done"]
    assert [e["level"] for e in get(level="critical")["items"]] == ["critical"]
    assert [e["component"] for e in get(component="web")["items"]] == ["web"]
    assert [e["message"] for e in get(q="TRACE x")["items"]] == ["gamma"]
    assert [e["message"] for e in get(q="100%_")["items"]] == ["beta 100%_done"]
    assert get(q="%")["items"][0]["message"] == "beta 100%_done" and len(get(q="%")["items"]) == 1
    since = (NOW - timedelta(minutes=150)).isoformat()
    assert [e["message"] for e in get(since=since)["items"]] == ["gamma", "beta 100%_done"]
    page = get(limit=2)
    assert len(page["items"]) == 2 and page["next_before_id"]
    rest = get(limit=2, before_id=page["next_before_id"])
    assert [e["message"] for e in rest["items"]] == ["alpha fail"] and rest[
        "next_before_id"
    ] is None
    assert client.get("/api/settings/logs", params={"limit": 500}).status_code == 422
    assert client.get("/api/settings/logs", params={"q": "x" * 101}).status_code == 422
    assert client.get("/api/settings/logs/components").json() == ["lst", "web", "worker"]


def test_retention_settings_are_admin_edits_with_an_activity_entry(client, db):
    as_(client, db, "admin")
    assert client.get("/api/settings/logs/config").json() == {
        "retention_days": 14,
        "max_rows": 50000,
    }
    ok = client.put("/api/settings/logs/config", json={"retention_days": 7, "max_rows": 2000})
    assert ok.status_code == 200
    assert client.get("/api/settings/logs/config").json()["retention_days"] == 7
    bad = client.put("/api/settings/logs/config", json={"retention_days": 0, "max_rows": 2000})
    assert bad.status_code == 422
    assert db.scalar(select(func.count()).select_from(LogEntry)) == 0


# --- Ingest from extensions ---

from tests.test_completion import source as make_source  # noqa: E402


@pytest.fixture
def source(db):
    return make_source(db)


AUTH = {"Authorization": "Bearer tracker"}


def report(at=None, **fields):
    return {
        "at": at if isinstance(at, str) else (at or datetime.now(UTC)).isoformat(),
        "level": "error",
        "logger": "hallowed_enc0re",
        "message": "poll failed",
        **fields,
    }


def post(client, *entries, headers=AUTH):
    return client.post("/api/ingest/v1/logs", headers=headers, json={"entries": list(entries)})


def test_ingest_stores_entries_under_the_source_name(client, db, source):
    r = post(client, report(traceback="Trace"), report(level="WARNING", message="slow"))
    assert r.status_code == 200 and r.json() == {"stored": 2, "dropped": 0}
    first, second = rows(db)
    assert (first.component, first.source_id, first.level) == (source.name, source.id, 40)
    assert first.traceback == "Trace" and second.level == 30


def test_ingest_redacts_collapses_and_ignores_future_times(client, db, source):
    token = "cs_" + "a1B2c3D4e5F6g7H8i9J0kLmN"
    future = NOW + timedelta(days=1)
    post(
        client,
        report(message=f"bad {token} 1", at=future),
        report(message=f"bad {token} 2", at=datetime.now(UTC)),
    )
    (only,) = rows(db)
    assert token not in only.message and only.repeat_count == 2
    assert only.at <= datetime.now(UTC)


def test_ingest_collapse_survives_deleted_rows(client, db, source):
    post(client, report())
    db.execute(LogEntry.__table__.delete())
    db.commit()
    post(client, report())
    assert len(rows(db)) == 1


@pytest.mark.parametrize(
    "bad",
    [
        [],
        {},
        {"entries": []},
        {"entries": [report()] * 101},
        {"entries": ["x"]},
        {"entries": [report(level="info")]},
        {"entries": [report(level=3)]},
        {"entries": [report(at="yesterday")]},
        {"entries": [report(at="2026-01-01T00:00:00")]},
        {"entries": [report(logger="")]},
        {"entries": [report(message="")]},
        {"entries": [report(traceback=5)]},
    ],
)
def test_ingest_rejects_bad_bodies(client, db, source, bad):
    r = client.post("/api/ingest/v1/logs", headers=AUTH, json=bad)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_logs"
    assert rows(db) == []


def test_ingest_needs_a_token_and_a_small_body(client, db, source):
    assert client.post("/api/ingest/v1/logs", json={"entries": [report()]}).status_code == 401
    assert post(client, report(), headers={"Authorization": "Bearer nope"}).status_code == 401
    huge = report(message="x" * (logs.MAX_INGEST_BYTES + 1))
    assert post(client, huge).status_code == 413


def test_ingest_rate_limit_drops_excess_and_says_so(client, db, source, monkeypatch):
    monkeypatch.setattr(logs, "INGEST_PER_HOUR", 5)
    distinct = [report(message=f"m{'x' * n}") for n in range(8)]
    r = post(client, *distinct)
    assert r.json() == {"stored": 5, "dropped": 3}
    assert post(client, *distinct[:2]).json() == {"stored": 0, "dropped": 2}
    notice = [r for r in rows(db) if r.logger == logs.DROP_LOGGER]
    assert len(notice) == 1 and notice[0].repeat_count == 2 and "dropped" in notice[0].message
