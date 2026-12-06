# ruff: noqa: F811
"""Tracker requests: `request.opened` (completion consumer 1.5) and `GET /api/v1/requests` (read API 1.7)."""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text

from enc0re.matching import requests as rm
from enc0re.models import CatalogTitle, OutboxEvent
from enc0re.settings import set_setting
from tests.conftest import login, make_user
from tests.test_claim_events import _same_shape
from tests.test_completion import source
from tests.test_ingest import manager  # noqa: F401
from tests.test_request_matching import match, request
from tests.test_tools import ROOT

MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}


@pytest.fixture
def world(db):
    db.add(CatalogTitle(media_type="movie", tmdb_id=603, title="Movie", popularity=1))
    set_setting(db, "matching.group_tags", ["GRP"])
    src = source(db, "tracker")
    db.commit()
    return src


def fresh(db, src, n=1, name="Movie 1999 2160p", **kw):
    """A request asked an hour ago, opened now (as ingest leaves it)."""
    kw.setdefault("requested_at_offset", 0)
    q = request(
        db, src, name, MOVIE, n=n, **{k: v for k, v in kw.items() if k != "requested_at_offset"}
    )
    now = db.scalar(select(func.now()))
    q.requested_at = now - timedelta(hours=1)
    if q.status == "open":
        q.opened_at = now
    db.commit()
    return q


def events(db) -> list[OutboxEvent]:
    db.expire_all()
    return list(
        db.scalars(
            select(OutboxEvent).where(OutboxEvent.type == "request.opened").order_by(OutboxEvent.id)
        )
    )


def announce(db) -> tuple[int, int]:
    result = rm.announce_opened(db)
    db.commit()
    return result


# ---------------------------------------------------------------- the event


def test_a_matched_open_request_is_announced_once_with_its_title(db, world):
    q = fresh(db, world, reward_amount=125000, reward_unit="BON", claimed_on_tracker=False)
    assert announce(db) == (0, 0)  # not matched yet
    match(db, q)
    assert announce(db) == (1, 0)
    assert announce(db) == (0, 0)  # the mark is written with the event
    (event,) = events(db)
    p = event.payload
    assert event.claim_id is None
    assert set(p) == {"event_id", "type", "version", "occurred_at", "request", "work"}
    assert p["request"] == {
        "id": q.id,
        "source": {"name": "tracker", "label": "Tracker"},
        "name": "Movie 1999 2160p",
        "url": "https://tracker.example/requests/1" if False else q.url,
        "requested_at": p["request"]["requested_at"],
        "claimed_on_tracker": False,
        "reward": {"amount": 125000.0, "unit": "BON"},
    }
    assert p["work"] == {
        "media_type": "movie",
        "tmdb_id": 603,
        "title": "Movie",
        "season_number": None,
        "episode_number": None,
        "variant_key": "res=2160p",
        "variant_label": "2160p",
        "path": "/title/movie/603",
    }

    doc = (ROOT / "docs/contracts/completion-event.md").read_text("utf-8")
    examples = {
        (ex := json.loads(block))["type"]: ex
        for block in re.findall(r"```json\n(.*?)```", doc, re.S)
    }
    sys.path.insert(0, str(ROOT / "adapters" / "testkit" / "src"))
    from enc0re_testkit import sample_event

    assert _same_shape(p, examples["request.opened"])
    assert _same_shape(p, sample_event(event_type="request.opened"))


def test_a_request_with_no_title_yet_is_announced_without_work(db, world):
    q = fresh(db, world, name="Mystery 1999")
    q.external_ids = {}
    db.commit()
    match(db, q)
    assert announce(db) == (1, 0)
    (event,) = events(db)
    assert event.payload["work"] is None
    assert event.payload["request"]["reward"] is None
    # Setting the title afterwards sends nothing more.
    db.execute(
        text("UPDATE tracker_request SET match_status = 'pending', title_set = CAST(:t AS jsonb)"),
        {"t": json.dumps({"media_type": "movie", "tmdb_id": 603, "season_number": None})},
    )
    db.commit()
    match(db, q)
    assert announce(db) == (0, 0)
    assert len(events(db)) == 1


def test_not_announced_when_pending_filled_dismissed_or_withdrawn(db, world):
    for n, kw in enumerate(
        [
            {"status": "pending"},
            {"status": "filled"},
            {"withdrawn_at": datetime(2026, 12, 1, tzinfo=UTC)},
        ],
        start=1,
    ):
        match(db, fresh(db, world, n=n, **kw)) if "withdrawn_at" not in kw else None
    dismissed = fresh(db, world, n=9, match_status="unresolved", match_reason="no_external_ids")
    dismissed.match_status = "dismissed"
    db.commit()
    assert announce(db) == (0, 0)
    assert events(db) == []


def test_skipped_for_good_when_old_or_already_released(db, world):
    old = fresh(db, world, n=1)
    old.requested_at = old.opened_at - timedelta(days=5)
    done = fresh(db, world, n=2, name="Movie 1999 1080p")
    db.commit()
    match(db, old)
    match(db, done)
    # A release of the group already covers `done`.
    from tests.test_request_matching import release

    release(db, "Movie.1999.1080p.WEB-DL-GRP", hours=24 * 400, ids=MOVIE)
    db.execute(text("UPDATE release SET published_at = now()"))
    db.commit()
    rm.refresh_fulfilment(db)
    db.commit()
    assert announce(db) == (0, 2)
    assert events(db) == []
    assert announce(db) == (0, 0)  # marked: never announced later


def test_a_reopened_request_is_announced_again(manager, db, world):  # noqa: F811
    from enc0re.ingest import submit_requests

    q = fresh(db, world)
    match(db, q)
    assert announce(db) == (1, 0)

    def send(**over):
        item = {
            "source_item_id": q.source_item_id,
            "name": q.name,
            "requested_at": datetime.now(UTC).isoformat(),
            "external_ids": MOVIE,
            **over,
        }
        submit_requests(db, world, {"contract": "1.4", "requests": [item]})
        db.commit()

    send(status="pending")
    assert announce(db) == (0, 0)
    send(status="open", reward={"amount": 5, "unit": "BON"})
    match_pending = rm.process_pending_requests()
    assert match_pending
    assert announce(db) == (1, 0)
    assert len(events(db)) == 2
    # A change while it stays open sends nothing.
    send(status="open", reward={"amount": 9, "unit": "BON"})
    rm.process_pending_requests()
    assert announce(db) == (0, 0)


def test_only_subscribers_get_request_opened(db, world):
    from enc0re import events as ev
    from enc0re.worker.main import run_once

    claims_only: list[dict] = []
    announcer: list[dict] = []
    ev.register_consumer("claims-only", claims_only.append)
    ev.register_consumer("announcer", announcer.append, events=["request.opened"])
    try:
        run_once()
        fresh(db, world)
        run_once()  # matches, then announces
        run_once()  # delivers
        assert [e["type"] for e in announcer] == ["request.opened"]
        assert claims_only == []
    finally:
        ev.unregister_consumer("claims-only")
        ev.unregister_consumer("announcer")


# ---------------------------------------------------------------- the read API


def token(client, db, name="reader") -> dict:
    make_user(db, name)
    login(client, name)
    r = client.post("/api/account/tokens", json={"name": "t"})
    assert r.status_code == 201, r.text
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_read_api_lists_requests(client, db, world):
    open_ = fresh(db, world, n=1, reward_amount=70, reward_unit="BON")
    match(db, open_)
    fresh(db, world, n=2, name="Movie 1999 1080p", status="pending")
    lost = fresh(
        db, world, n=3, name="Mystery", match_status="unresolved", match_reason="no_external_ids"
    )
    dismissed = fresh(db, world, n=4, name="Hidden")
    dismissed.match_status = "dismissed"
    db.commit()
    headers = token(client, db)

    assert client.get("/api/v1/requests").status_code == 401
    r = client.get("/api/v1/requests", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["total"], body["page"], body["page_size"]) == (2, 1, 50)
    first, second = body["items"]
    assert set(first) == {
        "id", "source", "source_label", "name", "url", "requested_at", "status", "fulfilled",
        "claimed_on_tracker", "reward", "matched", "media_type", "tmdb_id", "title",
        "season_number", "episode_number", "variant_key", "variant_label", "claimed_by",
    }  # fmt: skip
    assert (first["name"], first["status"], first["matched"], first["title"]) == (
        "Movie 1999 2160p",
        "open",
        True,
        "Movie",
    )
    assert first["reward"] == {"amount": 70.0, "unit": "BON"}
    assert (second["name"], second["matched"], second["media_type"], second["variant_key"]) == (
        "Mystery",
        False,
        None,
        None,
    )
    assert lost.id == second["id"]

    pending = client.get("/api/v1/requests", params={"status": "pending"}, headers=headers).json()
    assert [i["name"] for i in pending["items"]] == ["Movie 1999 1080p"]
    every = client.get("/api/v1/requests", params={"status": "all"}, headers=headers).json()
    assert every["total"] == 3
    assert (
        client.get("/api/v1/requests", params={"status": "bogus"}, headers=headers).status_code
        == 422
    )
    assert (
        client.get("/api/v1/requests", params={"source": "nope"}, headers=headers).json()["total"]
        == 0
    )
