"""Milestone 3 exit check, end to end through the reference adapter
(from backend/tests/test_exit_milestone3.py).

The adapter (adapters/reference, standard library only) posts sightings to
the core over HTTP; the worker's tasks match them; the reference consumer
polls the core for the completion event (contract 2.0).

Exit check: an eligible season pack completes a season claim exactly once. A
single episode, an ambiguous variant, an untrusted sighting, or a sighting
inside the tolerance window leaves it open. Replaying input and running the
worker again preserve the outcome. (The Python test also rolled back a
worker's transaction halfway; the Rust core's matching of one sighting is one
transaction, so that is not repeated here.)
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime, timedelta

import pytest

from conftest import ROOT, SERVER, login, make_user, run_task, set_setting

pytestmark = pytest.mark.skipif(SERVER != "rust", reason="consumer contract 2.0 is the Rust core's")

CLAIMED_AT = datetime.now(UTC) - timedelta(days=2)
PACK = "Show.S01.2160p.WEB-DL.DV-GRP"


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "adapters" / "reference" / "src"))
    for name in ("enc0re_reference_adapter", "enc0re_reference_adapter.source",
                 "enc0re_reference_adapter.consumer"):
        sys.modules.pop(name, None)
    from enc0re_reference_adapter import consumer, source

    return source, consumer


def torrent(n, name, published, **extra) -> dict:
    return {"id": n, "name": name, "uploaded_at": published.isoformat(), "tmdb": {"type": "tv", "id": 1399},
            "link": f"https://tracker.example/t/{n}", **extra}


@pytest.fixture
def world(client, db, tmp_path, monkeypatch):
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title, imdb_id) VALUES ('tv', 1399, 'Show', 'tt0944947')")
    db.execute("INSERT INTO catalog_season (series_id, season_number) VALUES (1399, 1)")
    make_user(db, "boss", role="admin")
    ann = make_user(db, "ann")
    claim = db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, created_at)"
        " VALUES (%s, 'tv', 1399, 1, 'res=2160p', 'Show', %s) RETURNING id", (ann, CLAIMED_AT),
    ).fetchone()[0]
    set_setting(db, "matching.group_tags", ["GRP"])
    # These tests cover the window; the default is 0.
    set_setting(db, "matching.tolerance_hours", 6)
    login(client, "boss")
    tokens = {}
    for name, mode in (("tracker", "trusted"), ("mirror", "review")):
        r = client.post("/api/sources", json={"name": name, "label": name.title(), "mode": mode})
        assert r.status_code in (200, 201), r.text
        tokens[name] = r.json()["token"]
    r = client.post("/api/consumers", json={"name": "reference", "label": "Reference", "events": ["claim.completed"]})
    assert r.status_code == 201, r.text
    events_file = tmp_path / "completions.jsonl"
    monkeypatch.setenv("ENC0RE_REFERENCE_EVENTS_FILE", str(events_file))
    return {"claim": claim, "tokens": tokens, "consumer": r.json()["token"], "events_file": events_file}


def worker_pass() -> None:
    """The worker's tasks that matter here, in its order."""
    for task in ("release-matching", "event-delivery", "consumers"):
        run_task(task)


def state(db) -> dict:
    """Everything the exit check cares about, for before/after comparisons."""
    one = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "claims": [tuple(r) for r in db.execute("SELECT id, state, completed_sighting_id FROM claim ORDER BY id")],
        "sightings": sorted(tuple(r) for r in db.execute(
            "SELECT source_item_id, source_id, match_status, match_reason, release_id FROM sighting")),
        "events": one("SELECT count(*) FROM outbox_event"),
        "completed_events": one("SELECT count(*) FROM claim_event WHERE kind = 'completed'"),
        "deliveries": sorted(tuple(r) for r in db.execute("SELECT consumer, status FROM outbox_delivery")),
        "releases": one("SELECT count(*) FROM release"),
    }


def reasons(db, source: str) -> dict[str, str]:
    return dict(db.execute(
        "SELECT s.source_item_id, s.match_reason FROM sighting s"
        " JOIN release_source r ON r.id = s.source_id WHERE r.name = %s", (source,)).fetchall())


def test_milestone_3_exit_check(base_url, db, world, adapter):
    source, consumer = adapter
    tracker = source.Core(base_url, world["tokens"]["tracker"])
    mirror = source.Core(base_url, world["tokens"]["mirror"])
    poller = consumer.ConsumerCore(base_url, world["consumer"])
    events_file = world["events_file"]
    now = datetime.now(UTC)

    # 1. Everything that must leave the claim open.
    tracker_feed = {"torrents": [
        torrent(1, "Show.S01E01.2160p.WEB-DL.DV-GRP", now),  # a single episode
        torrent(2, "Show.S01.2160p.WEB-DL.DV.HDR-GRP", now,  # ambiguous variant
                evidence={"resolution": ["1080p", "2160p"]}),
        torrent(3, "Show.S01.2160p.BluRay.REMUX-GRP", CLAIMED_AT + timedelta(hours=2)),  # in window
    ]}
    mirror_feed = {"torrents": [torrent(77, PACK, now)]}  # untrusted
    assert source.run(tracker, tracker_feed, batch_size=2).batches == 2
    assert source.run(mirror, mirror_feed).created == 1
    worker_pass()
    assert consumer.poll_once(poller).delivered == 0

    assert state(db)["claims"][0][1] == "active"
    assert reasons(db, "tracker") == {"1": "episode", "2": "ambiguous_variant", "3": "tolerance_window"}
    assert reasons(db, "mirror") == {"77": "untrusted_source"}
    assert not events_file.exists()

    # 2. The eligible season pack arrives; the adapter resumes after its checkpoint.
    tracker_feed["torrents"].append(torrent(4, PACK, now, season_pack=True, season=1, imdb="tt0944947"))
    resumed = source.run(tracker, tracker_feed)
    assert (resumed.created, resumed.unchanged, resumed.checkpoint) == (1, 0, "4")

    # The worker completes it once; the consumer receives the event once.
    worker_pass()
    assert consumer.poll_once(poller).delivered == 1
    after = state(db)
    assert after["claims"][0][1] == "completed"
    assert after["events"] == 1 and after["completed_events"] == 1
    assert after["deliveries"] == [("reference", "delivered")]
    lines = events_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    event = json.loads(lines[0])
    assert event["claim"]["id"] == world["claim"]
    assert event["release"]["name"] == PACK
    assert event["sighting"]["source"] == "tracker" and event["sighting"]["source_item_id"] == "4"
    # The untrusted mirror's sighting and the trusted one are the same release.
    assert after["releases"] == 2  # the pack (both sources) and the remux in the window

    # 3. Replay every feed from scratch and run the worker again: nothing changes.
    for core, feed in ((tracker, tracker_feed), (mirror, mirror_feed)):
        again = source.run(core, feed, replay=True)
        assert again.unchanged == again.accepted and again.created == again.updated == 0
    worker_pass()
    worker_pass()
    assert consumer.poll_once(poller).delivered == 0
    assert state(db) == after
    assert len(events_file.read_text(encoding="utf-8").splitlines()) == 1


def test_adapter_reports_core_errors(base_url, world, adapter):
    source, _ = adapter
    with pytest.raises(source.CoreError) as err:
        source.Core(base_url, "cs_wrong").source()
    assert err.value.status == 401 and err.value.code == "bad_token"
    with pytest.raises(source.CoreError) as err:
        source.Core(base_url, world["tokens"]["tracker"]).submit(
            [{"source_item_id": "x", "raw_name": "X", "published_at": "2026-01-01T00:00:00"}], None)
    assert err.value.status == 422 and err.value.code == "invalid_batch"
