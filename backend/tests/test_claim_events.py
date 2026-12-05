"""Claim lifecycle events for consumers (docs/scope/claim-events.md, contract 1.1)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
from sqlalchemy import select, text

from enc0re import events, extensions
from enc0re.claiming import expire_due_claims
from enc0re.models import CatalogTitle, ConsumerSubscription, OutboxEvent
from enc0re.worker.main import run_once
from tests.conftest import login, make_user

MOVIE = {"media_type": "movie", "tmdb_id": 100, "variant_key": "res=1080p"}
ROOT = Path(__file__).resolve().parents[2]
NEW_TYPES = ["claim.created", "claim.canceled", "claim.expired", "claim.renewed"]


@pytest.fixture
def group(client, db):
    db.add(CatalogTitle(media_type="movie", tmdb_id=100, title="The Movie"))
    db.commit()
    make_user(db, "boss", role="manager")
    make_user(db, "ann")
    login(client, "boss")
    assert client.patch("/api/group", json={"lifetime_days": 10}).status_code == 200
    client.cookies.clear()
    login(client, "ann")
    return client


def outbox(db) -> list[OutboxEvent]:
    db.expire_all()
    return list(db.scalars(select(OutboxEvent).order_by(OutboxEvent.created_at, OutboxEvent.id)))


def claim(client) -> int:
    r = client.post("/api/claims", json=MOVIE)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def as_manager(client):
    client.cookies.clear()
    login(client, "boss")


def _shape(value):
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items()}
    return type(value).__name__ if value is not None else "null"


def _same_shape(real: dict, other: dict) -> bool:
    """Same keys at every level; null matches any type (fields that may be null)."""

    def walk(a, b):
        if isinstance(a, dict) or isinstance(b, dict):
            return (
                isinstance(a, dict)
                and isinstance(b, dict)
                and a.keys() == b.keys()
                and all(walk(a[k], b[k]) for k in a)
            )
        return a is None or b is None or type(a) is type(b)

    return walk(real, other)


# ---------------------------------------------------------------- each transition


def test_create_writes_claim_created(group, db):
    cid = claim(group)
    (event,) = outbox(db)
    p = event.payload
    assert event.type == p["type"] == "claim.created" and event.claim_id == cid
    assert p["event_id"] == str(event.id) and p["version"] == 1
    assert p["claim"]["id"] == cid and p["claim"]["member"] == "ann"
    assert p["claim"]["expires_at"] is not None  # the group set a lifetime
    assert set(p) == {"event_id", "type", "version", "occurred_at", "claim"}


def test_claim_year_is_the_catalog_year_or_null(group, db):
    from datetime import date

    claim(group)
    assert outbox(db)[-1].payload["claim"]["year"] is None  # the catalog has no date
    db.get(CatalogTitle, ("movie", 100)).release_date = date(2008, 7, 18)
    db.add(
        CatalogTitle(media_type="tv", tmdb_id=200, title="The Show", release_date=date(2023, 1, 5))
    )
    db.commit()
    other = group.post("/api/claims", json={**MOVIE, "variant_key": "res=2160p"})
    assert other.status_code == 201, other.text
    assert outbox(db)[-1].payload["claim"]["year"] == 2008
    from enc0re.outbox import title_year

    assert title_year(db, "tv", 200) == 2023  # a series: its first air year
    assert title_year(db, "tv", 999) is None


def test_movie_completion_has_no_episode_count(group, db):
    cid = claim(group)
    as_manager(group)
    r = group.post(f"/api/claims/{cid}/complete", json={"reason": "Seen on the tracker"})
    assert r.status_code == 200, r.text
    (done,) = [e.payload for e in outbox(db) if e.type == "claim.completed"]
    assert done["completion"] == {
        "mode": "manual",
        "reason": "Seen on the tracker",
        "actor": "boss",
        "episode_count": None,
    }


def test_own_cancel_and_manager_release(group, db):
    first = claim(group)
    group.post(f"/api/claims/{first}/cancel", json={})
    second = claim(group)
    as_manager(group)
    group.post(f"/api/claims/{second}/cancel", json={"reason": "Duplicate."})
    canceled = [e.payload for e in outbox(db) if e.type == "claim.canceled"]
    assert [c["claim"]["id"] for c in canceled] == [first, second]
    assert canceled[0]["cancellation"] == {"actor": "ann", "reason": None}
    assert canceled[1]["cancellation"] == {"actor": "boss", "reason": "Duplicate."}


def test_renew_and_extend_write_claim_renewed(group, db):
    cid = claim(group)
    assert group.post(f"/api/claims/{cid}/renew").status_code == 200
    as_manager(group)
    r = group.post(f"/api/claims/{cid}/extend", json={"days": 3, "reason": "Travelling"})
    assert r.status_code == 200
    renewed = [e.payload for e in outbox(db) if e.type == "claim.renewed"]
    assert [r["renewal"] for r in renewed] == [
        {"mode": "renewed", "actor": "ann", "reason": None},
        {"mode": "extended", "actor": "boss", "reason": "Travelling"},
    ]
    assert renewed[1]["claim"]["expires_at"] > renewed[0]["claim"]["expires_at"]


def test_expiry_writes_claim_expired(group, db):
    cid = claim(group)
    db.execute(
        text("UPDATE claim SET expires_at = now() - interval '1 hour' WHERE id = :id"), {"id": cid}
    )
    db.commit()
    assert expire_due_claims(db) == [cid]
    db.commit()
    expired = [e for e in outbox(db) if e.type == "claim.expired"]
    assert len(expired) == 1 and expired[0].claim_id == cid
    assert expired[0].payload["claim"]["id"] == cid


def test_rolled_back_change_writes_no_event(group, db):
    from enc0re.claiming import cancel_claim
    from enc0re.models import User

    cid = claim(group)
    ann = db.scalar(select(User).where(User.username == "ann"))
    cancel_claim(db, cid, ann, None)
    db.rollback()
    assert [e.type for e in outbox(db)] == ["claim.created"]


# ---------------------------------------------------------------- documented shapes


def test_events_match_the_documented_examples(group, db):
    """Each type's example in docs/contracts/completion-event.md and the test kit's
    sample have the fields of a real event."""
    cid = claim(group)
    group.post(f"/api/claims/{cid}/renew")
    group.post(f"/api/claims/{cid}/cancel", json={})
    cid2 = claim(group)
    db.execute(
        text("UPDATE claim SET expires_at = now() - interval '1 hour' WHERE id = :id"), {"id": cid2}
    )
    db.commit()
    expire_due_claims(db)
    db.commit()
    real = {e.type: e.payload for e in outbox(db)}
    assert set(real) == set(NEW_TYPES)

    doc = (ROOT / "docs/contracts/completion-event.md").read_text("utf-8")
    examples = {
        (ex := json.loads(block))["type"]: ex
        for block in re.findall(r"```json\n(.*?)```", doc, re.S)
    }
    sys.path.insert(0, str(ROOT / "adapters" / "testkit" / "src"))
    from enc0re_testkit import sample_event

    for event_type in NEW_TYPES:
        assert _same_shape(real[event_type], examples[event_type]), event_type
        assert _same_shape(real[event_type], sample_event(event_type=event_type)), event_type


# ---------------------------------------------------------------- subscriptions


@pytest.fixture
def recorders():
    old: list[dict] = []
    new: list[dict] = []
    events.register_consumer("old-style", old.append)
    events.register_consumer("subscriber", new.append, events=["claim.created", "claim.canceled"])
    yield old, new
    events.unregister_consumer("old-style")
    events.unregister_consumer("subscriber")


def test_consumers_get_only_the_types_they_name(group, db, recorders):
    old, new = recorders
    run_once()  # the worker sees both consumers before the claim exists
    cid = claim(group)
    group.post(f"/api/claims/{cid}/renew")
    group.post(f"/api/claims/{cid}/cancel", json={})
    run_once()
    assert old == []  # a 1.0-style consumer never sees the new types
    assert [e["type"] for e in new] == ["claim.created", "claim.canceled"]  # in order
    run_once()
    assert len(new) == 2  # nothing delivered twice


def test_resubscribing_starts_a_new_stream(group, db):
    received: list[dict] = []
    events.register_consumer("toggler", received.append, events=["claim.created"])
    try:
        run_once()
        claim(group)
        run_once()
        assert len(received) == 1
        events.register_consumer("toggler", received.append, events=["claim.completed"])
        run_once()
        assert db.scalars(
            select(ConsumerSubscription.event_type).where(
                ConsumerSubscription.consumer == "toggler"
            )
        ).all() == ["claim.completed"]
        claim_two = {**MOVIE, "tmdb_id": 100, "variant_key": "res=2160p"}
        group.post("/api/claims", json=claim_two)
        events.register_consumer("toggler", received.append, events=["claim.created"])
        run_once()
        # The claim made while unsubscribed is not sent after subscribing again.
        assert len(received) == 1
    finally:
        events.unregister_consumer("toggler")


# ---------------------------------------------------------------- registration


def reg(**consumer) -> dict:
    return {
        "contract": "1.0",
        "capabilities": {"completion_consumer": {"deliver": "json:dumps", **consumer}},
    }


def test_registration_without_events_gets_claim_completed():
    ext = extensions.parse_registration("x", reg(contract="1.0"), None)
    assert ext.capabilities["completion_consumer"].events == ("claim.completed",)


def test_registration_with_events():
    ext = extensions.parse_registration(
        "x", reg(contract="1.1", events=["claim.created", "claim.completed"]), None
    )
    assert ext.capabilities["completion_consumer"].events == ("claim.created", "claim.completed")
    assert extensions.check_extension(ext, {}).ok


@pytest.mark.parametrize(
    ("consumer", "message"),
    [
        (
            {"contract": "1.0", "events": ["claim.created"]},
            "needs completion_consumer contract 1.1",
        ),
        ({"contract": "1.1", "events": ["claim.teleported"]}, "unknown event type"),
        ({"contract": "1.1", "events": []}, "non-empty list"),
        ({"contract": "1.1", "events": "claim.created"}, "non-empty list"),
        ({"contract": "1.1", "events": ["claim.created", "claim.created"]}, "twice"),
    ],
)
def test_bad_events_are_refused(consumer, message):
    with pytest.raises(extensions.RegistrationError, match=message):
        extensions.parse_registration("x", reg(**consumer), None)


def test_release_source_takes_no_events():
    raw = {
        "contract": "1.0",
        "capabilities": {"release_source": {"contract": "1.0", "events": ["claim.created"]}},
    }
    with pytest.raises(extensions.RegistrationError, match="takes no 'events'"):
        extensions.parse_registration("x", raw, None)
