"""Milestone 3 exit check, end to end through the reference adapter.

The adapter (adapters/reference, a separate package that imports nothing from
the core) posts sightings to a real HTTP server; the worker matches them and
delivers completion events to the reference consumer.

Exit check (PROJECT_PLAN.md): an eligible season pack completes a season claim
exactly once. A single episode, an ambiguous variant, an untrusted sighting,
or a sighting inside the tolerance window leaves it open. Restarting the
worker or replaying input preserves the outcome.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import uvicorn
from sqlalchemy import func, select, text

from claims import events
from claims.models import (
    CatalogSeason,
    CatalogTitle,
    Claim,
    ClaimEvent,
    OutboxDelivery,
    OutboxEvent,
    Sighting,
)
from claims.settings import set_setting
from claims.worker.main import run_once
from tests.conftest import login, make_user

ADAPTER = Path(__file__).resolve().parents[2] / "adapters" / "reference" / "src"
sys.path.insert(0, str(ADAPTER))
from claims_reference_adapter import consumer as reference_consumer  # noqa: E402
from claims_reference_adapter.source import Core, CoreError, run  # noqa: E402

CLAIMED_AT = datetime.now(UTC) - timedelta(days=2)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def torrent(n, name, published, **extra) -> dict:
    return {
        "id": n,
        "name": name,
        "uploaded_at": iso(published),
        "tmdb": {"type": "tv", "id": 1399},
        "link": f"https://tracker.example/t/{n}",
        **extra,
    }


@pytest.fixture
def server():
    """The core's web app on a real port."""
    from claims.web.app import create_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    srv = uvicorn.Server(
        uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def events_file(tmp_path, monkeypatch):
    path = tmp_path / "completions.jsonl"
    monkeypatch.setenv("CLAIMS_REFERENCE_EVENTS_FILE", str(path))
    events.register_consumer("reference-jsonl", reference_consumer.deliver)
    yield path
    events.unregister_consumer("reference-jsonl")


@pytest.fixture
def world(client, db):
    db.add_all(
        [
            CatalogTitle(media_type="tv", tmdb_id=1399, title="Show", imdb_id="tt0944947"),
            CatalogSeason(series_id=1399, season_number=1),
        ]
    )
    make_user(db, "boss", role="manager")
    ann = make_user(db, "ann")
    claim = Claim(
        member_id=ann.id,
        media_type="tv",
        tmdb_id=1399,
        season_number=1,
        variant_key="res=2160p",
        title_snapshot="Show",
        created_at=CLAIMED_AT,
    )
    db.add(claim)
    set_setting(db, "matching.group_tags", ["GRP"])
    # These tests cover the window; the default is 0.
    set_setting(db, "matching.tolerance_hours", 6)
    db.commit()
    login(client, "boss")
    tokens = {}
    for name, trusted in (("tracker", True), ("mirror", False)):
        r = client.post(
            "/api/sources", json={"name": name, "label": name.title(), "trusted": trusted}
        )
        tokens[name] = r.json()["token"]
    return {"claim": claim.id, "tokens": tokens}


def snapshot(db) -> dict:
    """Everything the exit check cares about, for before/after comparisons."""
    db.expire_all()
    return {
        "claims": sorted(
            db.execute(select(Claim.id, Claim.state, Claim.completed_sighting_id)).all()
        ),
        "sightings": sorted(
            db.execute(
                select(
                    Sighting.source_item_id,
                    Sighting.source_id,
                    Sighting.match_status,
                    Sighting.match_reason,
                    Sighting.release_id,
                )
            ).all()
        ),
        "events": db.scalar(select(func.count()).select_from(OutboxEvent)),
        "completed_events": db.scalar(
            select(func.count()).select_from(ClaimEvent).where(ClaimEvent.kind == "completed")
        ),
        "deliveries": sorted(
            db.execute(select(OutboxDelivery.consumer, OutboxDelivery.status)).all()
        ),
        "releases": db.scalar(text("SELECT count(*) FROM release")),
    }


def reasons(db, source: str) -> dict[str, str]:
    db.expire_all()
    rows = db.execute(
        text(
            "SELECT s.source_item_id, s.match_reason FROM sighting s"
            " JOIN release_source r ON r.id = s.source_id WHERE r.name = :n"
        ),
        {"n": source},
    ).all()
    return dict(rows)


def test_milestone_3_exit_check(server, db, world, events_file):
    tracker = Core(server, world["tokens"]["tracker"])
    mirror = Core(server, world["tokens"]["mirror"])
    now = datetime.now(UTC)
    pack = "Show.S01.2160p.WEB-DL.DV-GRP"

    # 1. Everything that must leave the claim open.
    tracker_feed = {
        "torrents": [
            torrent(1, "Show.S01E01.2160p.WEB-DL.DV-GRP", now),  # a single episode
            torrent(
                2,
                "Show.S01.2160p.WEB-DL.DV.HDR-GRP",
                now,  # ambiguous variant
                evidence={"resolution": ["1080p", "2160p"]},
            ),
            torrent(
                3, "Show.S01.2160p.BluRay.REMUX-GRP", CLAIMED_AT + timedelta(hours=2)
            ),  # in window
        ]
    }
    mirror_feed = {"torrents": [torrent(77, pack, now)]}  # untrusted
    assert run(tracker, tracker_feed, batch_size=2).batches == 2
    assert run(mirror, mirror_feed).created == 1
    run_once()

    assert snapshot(db)["claims"][0][1] == "active"
    assert reasons(db, "tracker") == {
        "1": "episode",
        "2": "ambiguous_variant",
        "3": "tolerance_window",
    }
    assert reasons(db, "mirror") == {"77": "untrusted_source"}
    assert not events_file.exists()

    # 2. The eligible season pack arrives; the adapter resumes after its checkpoint.
    tracker_feed["torrents"].append(
        torrent(4, pack, now, season_pack=True, season=1, imdb="tt0944947")
    )
    resumed = run(tracker, tracker_feed)
    assert (resumed.created, resumed.unchanged, resumed.checkpoint) == (1, 0, "4")

    # A worker crashes mid-transaction while completing it: nothing sticks.
    from claims.db import get_sessionmaker
    from claims.matching.apply import process_sighting

    crashed = get_sessionmaker()()
    sid = crashed.scalar(select(Sighting.id).where(Sighting.source_item_id == "4"))
    assert process_sighting(crashed, sid).reason == "completed"
    crashed.rollback()
    crashed.close()
    assert snapshot(db)["claims"][0][1] == "active"

    # The restarted worker completes it once and delivers the event once.
    run_once()
    after = snapshot(db)
    assert after["claims"][0][1] == "completed"
    assert after["events"] == 1 and after["completed_events"] == 1
    assert after["deliveries"] == [("reference-jsonl", "delivered")]
    lines = events_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event["claim"]["id"] == world["claim"]
    assert event["release"]["name"] == pack
    assert event["sighting"]["source"] == "tracker" and event["sighting"]["source_item_id"] == "4"
    # The untrusted mirror's sighting and the trusted one are the same release.
    assert after["releases"] == 2  # the pack (both sources) and the remux in the window

    # 3. Replay every feed from scratch and restart the worker: nothing changes.
    for core, feed in ((tracker, tracker_feed), (mirror, mirror_feed)):
        again = run(core, feed, replay=True)
        assert again.unchanged == again.accepted and again.created == again.updated == 0
    run_once()
    run_once()
    assert snapshot(db) == after
    # Delivery is at least once; even a forced redelivery leaves one line.
    db.execute(text("UPDATE outbox_delivery SET status = 'pending', next_attempt_at = now()"))
    db.commit()
    run_once()
    assert len(events_file.read_text(encoding="utf-8").splitlines()) == 1


def test_adapter_reports_core_errors(server, world):
    with pytest.raises(CoreError) as err:
        Core(server, "cs_wrong").source()
    assert err.value.status == 401 and err.value.code == "bad_token"
    with pytest.raises(CoreError) as err:
        Core(server, world["tokens"]["tracker"]).submit(
            [{"source_item_id": "x", "raw_name": "X", "published_at": "2026-01-01T00:00:00"}], None
        )
    assert err.value.status == 422 and err.value.code == "invalid_batch"
