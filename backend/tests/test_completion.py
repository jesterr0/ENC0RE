"""Milestone 3.5: the completion transaction (once, atomically, with an outbox event)."""

from __future__ import annotations

import json
import re
import sys
import threading
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from enc0re.ingest import hash_token
from enc0re.matching.apply import process_sighting
from enc0re.models import (
    CatalogSeason,
    CatalogTitle,
    Claim,
    ClaimEvent,
    OutboxEvent,
    Release,
    ReleaseSource,
    Sighting,
)
from enc0re.settings import set_setting
from tests.conftest import login, make_user

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
PACK = "Show.S01.2160p.WEB-DL.DV-GRP"


@pytest.fixture
def claim_id(db):
    db.add_all(
        [
            CatalogTitle(
                media_type="tv", tmdb_id=1399, title="Show", release_date=date(2011, 4, 17)
            ),
            CatalogSeason(series_id=1399, season_number=1, episode_count=10),
        ]
    )
    ann = make_user(db, "ann")
    claim = Claim(
        member_id=ann.id,
        media_type="tv",
        tmdb_id=1399,
        season_number=1,
        variant_key="res=2160p",
        title_snapshot="Show",
        created_at=T0,
    )
    db.add(claim)
    set_setting(db, "matching.group_tags", ["GRP"])
    # These tests cover the window; the default is 0.
    set_setting(db, "matching.tolerance_hours", 6)
    db.commit()
    return claim.id


def source(db, name="tracker", mode="trusted") -> ReleaseSource:
    s = ReleaseSource(name=name, label=name.title(), mode=mode, token_hash=hash_token(name))
    db.add(s)
    db.commit()
    return s


def sighting(db, src, name=PACK, item="1", hours=24, evidence=None) -> int:
    s = Sighting(
        source_id=src.id,
        source_item_id=item,
        raw_name=name,
        published_at=T0 + timedelta(hours=hours),
        external_ids={"tmdb": {"media_type": "tv", "id": 1399}},
        evidence=evidence or {},
        url=f"https://{src.name}.example/t/{item}",
    )
    db.add(s)
    db.commit()
    return s.id


def count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


def test_season_pack_completes_the_claim(db, claim_id):
    sid = sighting(db, source(db))
    d = process_sighting(db, sid)
    db.commit()
    assert d.reason == "completed"

    db.expire_all()
    claim = db.get(Claim, claim_id)
    assert claim.state == "completed" and claim.closed_at is not None
    assert claim.completion_mode == "automatic" and claim.closed_by_id is None
    release = db.get(Release, claim.completed_release_id)
    assert (release.name, release.name_key, release.group_tag) == (
        PACK,
        PACK.lower(),
        "GRP",
    )
    assert release.published_at == T0 + timedelta(hours=24)
    assert claim.completed_sighting_id == sid

    s = db.get(Sighting, sid)
    assert (s.match_status, s.match_reason, s.claim_id, s.release_id) == (
        "matched",
        "completed",
        claim_id,
        release.id,
    )
    assert s.parsed["attributes"]["dr"] == ["dv"]

    kinds = list(db.scalars(select(ClaimEvent.kind).where(ClaimEvent.claim_id == claim_id)))
    assert kinds == ["completed"]

    (event,) = db.scalars(select(OutboxEvent))
    assert event.type == "claim.completed" and event.claim_id == claim_id
    p = event.payload
    assert p["event_id"] == str(event.id)
    assert p["claim"] == {
        "id": claim_id,
        "member": "ann",
        "media_type": "tv",
        "tmdb_id": 1399,
        "season_number": 1,
        "variant_key": "res=2160p",
        "title": "Show",
        "year": 2011,
        "created_at": T0.isoformat(),
        "expires_at": None,
    }
    assert p["completion"] == {
        "mode": "automatic",
        "reason": f"Matched {PACK} from Tracker.",
        "actor": None,
        "episode_count": 10,
    }
    assert p["release"] == {"id": release.id, "name": PACK}
    assert p["sighting"]["source"] == "tracker" and p["sighting"]["source_item_id"] == "1"


def test_pack_for_a_season_tmdb_does_not_list(db, client, claim_id):
    """Decision 0002: a season number is the release's own. The series lists only
    season 1; an S02 pack records a visible release and completes an S2 claim."""
    s2 = Claim(
        member_id=db.get(Claim, claim_id).member_id,
        media_type="tv",
        tmdb_id=1399,
        season_number=2,
        variant_key="res=2160p",
        title_snapshot="Show",
        created_at=T0,
    )
    db.add(s2)
    db.commit()
    src = source(db)
    sid = sighting(db, src, name="Show.S02.2160p.WEB-DL.DV-GRP")
    assert process_sighting(db, sid).reason == "completed"
    db.commit()
    db.expire_all()
    assert db.get(Claim, s2.id).state == "completed"
    assert db.get(Claim, claim_id).state == "active"
    # The catalog has no count for an unlisted season.
    (event,) = db.scalars(select(OutboxEvent))
    assert event.payload["completion"]["episode_count"] is None

    # Nobody claimed S3: its pack is still recorded, and shows on the title page.
    sid = sighting(db, src, name="Show.S03.2160p.WEB-DL.DV-GRP", item="2")
    assert process_sighting(db, sid).reason == "no_active_claim"
    db.commit()
    login(client, "ann")
    h = client.get("/api/titles/tv/1399/history").json()
    assert [(s["season_number"], s["listed"]) for s in h["seasons"]] == [
        (1, True),
        (2, False),
        (3, False),
    ]
    assert [(r["season_number"], r["name"]) for r in h["releases"]] == [
        (2, "Show.S02.2160p.WEB-DL.DV-GRP"),
        (3, "Show.S03.2160p.WEB-DL.DV-GRP"),
    ]


def _shape(value):
    """Keys all the way down; leaves become their JSON type (None stays None)."""
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items()}
    return None if value is None else type(value).__name__


def test_event_matches_the_documented_example(db, claim_id):
    """docs/reference/contracts/completion-event.md's example and the test kit's sample_event
    have exactly the fields and types of a real event."""
    sid = sighting(db, source(db))
    process_sighting(db, sid)
    db.commit()
    (event,) = db.scalars(select(OutboxEvent))
    doc = (
        Path(__file__).resolve().parents[2] / "docs/reference/contracts/completion-event.md"
    ).read_text("utf-8")
    example = json.loads(re.search(r"```json\n(.*?)```", doc, re.S)[1])
    assert _shape(event.payload) == _shape(example)
    assert event.payload["completion"]["reason"] == f"Matched {PACK} from Tracker."

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "adapters" / "testkit" / "src"))
    from enc0re_testkit import sample_event

    assert _shape(sample_event()) == _shape(example)
    manual = sample_event(manual=True)
    assert manual["release"] is None and manual["completion"]["actor"]


def test_second_sighting_of_the_release_does_not_complete_again(db, claim_id):
    first = sighting(db, source(db))
    second = sighting(db, source(db, "mirror"), name="show s01 2160p web-dl dv-grp")
    process_sighting(db, first)
    db.commit()
    d = process_sighting(db, second)
    db.commit()
    assert d.reason in ("claim_closed", "no_active_claim")
    assert count(db, OutboxEvent) == 1
    assert count(db, Release) == 1
    assert db.get(Sighting, second).release_id == db.get(Sighting, first).release_id


@pytest.mark.parametrize("same_release", [True, False], ids=["same release", "other releases"])
def test_parallel_sightings_complete_at_most_once(db, claim_id, same_release):
    """Six sightings race for one claim: one completion, one event.

    With different release names the release upsert doesn't serialise them,
    so only the claim row lock does (mutation-checked).
    """
    from enc0re.db import get_sessionmaker

    ids = [
        sighting(
            db,
            source(db, f"src{i}"),
            name=PACK if same_release else f"Show.S01.2160p.WEB-DL.REPACK{i}-GRP",
            item=str(i),
        )
        for i in range(6)
    ]
    barrier = threading.Barrier(len(ids))
    reasons, errors = [], []

    def work(sid):
        session = get_sessionmaker()()
        try:
            barrier.wait()
            d = process_sighting(session, sid)
            session.commit()
            reasons.append(d.reason)
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=work, args=(i,)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert reasons.count("completed") == 1
    assert set(reasons) <= {"completed", "claim_closed", "no_active_claim"}
    assert count(db, OutboxEvent) == 1
    assert count(db, ClaimEvent, ClaimEvent.kind == "completed") == 1
    assert count(db, Release) == (1 if same_release else 6)
    assert count(db, Sighting, Sighting.match_reason == "completed") == 1


def test_rollback_leaves_no_trace(db, claim_id):
    sid = sighting(db, source(db))
    process_sighting(db, sid)
    db.rollback()
    db.expire_all()
    assert db.get(Claim, claim_id).state == "active"
    assert count(db, OutboxEvent) == 0
    assert count(db, ClaimEvent) == 0
    assert db.get(Sighting, sid).match_status == "pending"


def test_processed_sighting_is_skipped(db, claim_id):
    sid = sighting(db, source(db))
    process_sighting(db, sid)
    db.commit()
    assert process_sighting(db, sid) is None


@pytest.mark.parametrize(
    ("kw", "status", "reason", "release"),
    [
        ({"name": "Show.S01E05.2160p.WEB-DL-GRP"}, "ignored", "episode", False),
        ({"hours": 3}, "unresolved", "tolerance_window", True),
        ({"hours": -30}, "matched", "predates_claim", True),
        (
            {
                "name": "Show.S01.2160p.WEB-DL.DV.HDR-GRP",
                "evidence": {"resolution": ["1080p", "2160p"]},
            },
            "unresolved",
            "ambiguous_variant",
            False,
        ),
    ],
)
def test_claim_stays_open(db, claim_id, kw, status, reason, release):
    sid = sighting(db, source(db), **kw)
    process_sighting(db, sid)
    db.commit()
    db.expire_all()
    assert db.get(Claim, claim_id).state == "active"
    s = db.get(Sighting, sid)
    assert (s.match_status, s.match_reason) == (status, reason)
    assert (s.release_id is not None) == release
    assert count(db, OutboxEvent) == 0


def check_releases(client, claim_id, db) -> int:
    """How many releases the claim form shows for the claimed season and variant."""
    db.execute(text("UPDATE claim SET state = 'canceled' WHERE id = :id"), {"id": claim_id})
    db.commit()
    r = client.get(
        "/api/claims/check",
        params={
            "media_type": "tv",
            "tmdb_id": 1399,
            "season_number": 1,
            "variant_key": "res=2160p",
        },
    )
    assert r.status_code == 200, r.text
    return len(r.json()["releases"])


def test_untrusted_source_waits_for_confirmation(db, client, claim_id):
    sid = sighting(db, source(db, mode="review"))
    process_sighting(db, sid)
    db.commit()
    db.expire_all()
    assert db.get(Claim, claim_id).state == "active"
    s = db.get(Sighting, sid)
    assert (s.match_status, s.match_reason, s.claim_id, s.release_id) == (
        "unresolved",
        "untrusted_source",
        claim_id,
        None,
    )
    assert count(db, Release) == 0
    # Not a release yet: the claim form shows none.
    make_user(db, "bob")
    login(client, "bob")
    assert check_releases(client, claim_id, db) == 0


def test_confirming_an_untrusted_sighting(db, client, claim_id):
    sid = sighting(db, source(db, mode="review"))
    process_sighting(db, sid)
    db.commit()
    make_user(db, "boss", role="manager")
    login(client, "boss")
    updated_at = db.get(Sighting, sid).updated_at
    stale = client.post(
        f"/api/sightings/{sid}/confirm",
        json={"updated_at": (updated_at - timedelta(seconds=1)).isoformat()},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "sighting_changed"
    r = client.post(
        f"/api/sightings/{sid}/confirm",
        json={"updated_at": updated_at.isoformat()},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["reason"], body["confirmed_by"]) == (
        "matched",
        "completed",
        "boss",
    )

    db.expire_all()
    claim = db.get(Claim, claim_id)
    assert claim.state == "completed" and claim.completed_sighting_id == sid
    assert db.get(Release, claim.completed_release_id).name == PACK
    event = db.scalar(select(ClaimEvent).where(ClaimEvent.kind == "completed"))
    assert "confirmed by boss" in event.reason
    # A completed sighting can't be confirmed again.
    assert (
        client.post(
            f"/api/sightings/{sid}/confirm",
            json={"updated_at": db.get(Sighting, sid).updated_at.isoformat()},
        ).status_code
        == 409
    )


def test_confirming_without_a_claim_records_the_release(db, client, claim_id):
    db.execute(text("UPDATE claim SET state = 'canceled' WHERE id = :id"), {"id": claim_id})
    db.commit()
    sid = sighting(db, source(db, mode="review"))
    process_sighting(db, sid)
    db.commit()
    make_user(db, "boss", role="manager")
    login(client, "boss")
    assert check_releases(client, claim_id, db) == 0
    body = client.post(
        f"/api/sightings/{sid}/confirm",
        json={"updated_at": db.get(Sighting, sid).updated_at.isoformat()},
    ).json()
    assert (body["status"], body["reason"]) == ("matched", "no_active_claim")
    assert check_releases(client, claim_id, db) == 1


def test_trusting_a_source_matches_its_waiting_sightings(db, client, claim_id):
    src = source(db, mode="review")
    sid = sighting(db, src)
    process_sighting(db, sid)
    db.commit()
    make_user(db, "boss", role="admin")
    login(client, "boss")
    assert client.patch(f"/api/sources/{src.id}", json={"mode": "trusted"}).status_code == 200
    db.expire_all()
    assert db.get(Sighting, sid).match_status == "pending"
    process_sighting(db, sid)
    db.commit()
    db.expire_all()
    assert db.get(Claim, claim_id).state == "completed"


def test_cancelled_claim_is_not_completed(db, claim_id):
    sid = sighting(db, source(db))
    db.execute(text("UPDATE claim SET state = 'canceled' WHERE id = :id"), {"id": claim_id})
    db.commit()
    assert process_sighting(db, sid).reason == "no_active_claim"
    db.commit()
    assert count(db, OutboxEvent) == 0


def test_claim_detail_shows_what_completed_it(db, client, claim_id):
    sid = sighting(db, source(db))
    process_sighting(db, sid)
    db.commit()
    current_sighting = db.get(Sighting, sid)
    current_sighting.url = "https://tracker.example/t/corrected"
    current_sighting.published_at += timedelta(days=1)
    db.commit()
    login(client, "ann")
    body = client.get(f"/api/claims/{claim_id}").json()
    published = datetime.fromisoformat(body["completion"].pop("published_at"))
    assert published == T0 + timedelta(hours=24)
    assert body["state"] == "completed"
    assert body["completion"] == {
        "mode": "automatic",
        "release_id": db.get(Sighting, sid).release_id,
        "release_name": PACK,
        "source": "Tracker",
        "source_item_id": "1",
        "url": "https://tracker.example/t/1",
    }
    assert [e["kind"] for e in body["events"]] == ["completed"]


S02 = "Show.S02.2160p.WEB-DL-GRP"


def _misfile(db, release_id: int) -> None:
    """What an older parser might have done: the release on other work."""
    db.execute(
        text("UPDATE release SET variant_key = 'res=1080p' WHERE id = :id"), {"id": release_id}
    )
    db.commit()


def test_rematch_moves_a_release_nothing_holds(db, claim_id):
    from enc0re.matching.queue import requeue

    src = source(db)
    sid = sighting(db, src, name=S02)
    first = process_sighting(db, sid)
    db.commit()
    release_id = db.get(Sighting, sid).release_id
    _misfile(db, release_id)

    assert requeue(db) == 1
    db.commit()
    d = process_sighting(db, sid)
    db.commit()
    assert (first.reason, d.reason) == ("no_active_claim", "no_active_claim")
    db.expire_all()
    release = db.get(Release, release_id)
    assert (release.season_number, release.variant_key) == (2, "res=2160p")
    assert db.get(Sighting, sid).release_id == release_id
    assert count(db, Release) == 1


def test_matched_sighting_holds_its_release(db, claim_id):
    a = sighting(db, source(db, "a"), name=S02)
    process_sighting(db, a)
    db.commit()
    release_id = db.get(Sighting, a).release_id
    _misfile(db, release_id)

    b = sighting(db, source(db, "b"), name=S02)
    d = process_sighting(db, b)
    db.commit()
    assert d.reason == "release_conflict"
    db.expire_all()
    assert db.get(Release, release_id).variant_key == "res=1080p"


def test_trusted_source_moves_a_release_only_observe_sightings_hold(db, claim_id):
    # An observe tracker with wrong IDs records the name on other work first.
    watch = sighting(db, source(db, "watch", mode="observe"), item="w1")
    process_sighting(db, watch)
    db.commit()
    release_id = db.get(Sighting, watch).release_id
    _misfile(db, release_id)

    sid = sighting(db, source(db))
    d = process_sighting(db, sid)
    db.commit()
    assert d.reason == "completed"
    db.expire_all()
    release = db.get(Release, release_id)
    assert (release.season_number, release.variant_key) == (1, "res=2160p")
    assert db.get(Claim, claim_id).completed_release_id == release_id
    # The observe sighting still points at the release: same name, same torrent.
    assert db.get(Sighting, watch).release_id == release_id
    assert count(db, Release) == 1


def test_review_source_takes_a_release_from_observe_on_confirmation(db, claim_id):
    watch = sighting(db, source(db, "watch", mode="observe"), item="w1")
    process_sighting(db, watch)
    db.commit()
    _misfile(db, db.get(Sighting, watch).release_id)

    sid = sighting(db, source(db, "slow", mode="review"))
    d = process_sighting(db, sid)
    db.commit()
    # Waits for a manager as any review sighting does, not as a conflict.
    assert d.reason == "untrusted_source" and d.move_release


def test_observe_sighting_never_moves_a_release(db, claim_id):
    sid = sighting(db, source(db))
    process_sighting(db, sid)
    db.commit()
    release_id = db.get(Sighting, sid).release_id
    db.execute(text("UPDATE claim SET completed_release_id = NULL"))
    _misfile(db, release_id)

    watch = sighting(db, source(db, "watch", mode="observe"), item="w1")
    d = process_sighting(db, watch)
    db.commit()
    assert (d.status, d.reason) == ("ignored", "release_conflict")
    db.expire_all()
    assert db.get(Release, release_id).variant_key == "res=1080p"


def test_trusted_and_observe_holders_keep_the_release(db, claim_id):
    watch = sighting(db, source(db, "watch", mode="observe"), item="w1")
    process_sighting(db, watch)
    other = sighting(db, source(db, "other"), item="o1", hours=-48)
    process_sighting(db, other)
    db.commit()
    release_id = db.get(Sighting, watch).release_id
    _misfile(db, release_id)

    d = process_sighting(db, sighting(db, source(db)))
    db.commit()
    assert d.reason == "release_conflict"
    db.expire_all()
    assert db.get(Release, release_id).variant_key == "res=1080p"


def test_completed_claim_holds_its_release(db, claim_id):
    sid = sighting(db, source(db))
    process_sighting(db, sid)
    db.commit()
    release_id = db.get(Claim, claim_id).completed_release_id
    _misfile(db, release_id)
    # Even with every sighting queued again, the completion pins the release.
    db.execute(text("UPDATE sighting SET match_status = 'pending', match_reason = NULL"))
    db.commit()
    d = process_sighting(db, sid)
    db.commit()
    assert d.reason == "release_conflict"
    db.expire_all()
    assert db.get(Release, release_id).variant_key == "res=1080p"
