"""Milestone 3.6: worker jobs (matching retries, event delivery) and operator review."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update

from enc0re import events
from enc0re.matching import queue
from enc0re.models import (
    CatalogSeason,
    CatalogSyncState,
    CatalogTitle,
    Claim,
    ClaimEvent,
    Consumer,
    InboxNotice,
    OutboxDelivery,
    OutboxEvent,
    Sighting,
)
from enc0re.settings import set_setting
from enc0re.worker.main import catalog_refresh_due, run_once
from tests.conftest import login, make_user

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
PACK = "Show.S01.2160p.WEB-DL.DV-GRP"


def item(n, name=PACK, hours=24, **over) -> dict:
    return {
        "source_item_id": str(n),
        "raw_name": name,
        "published_at": (T0 + timedelta(hours=hours)).isoformat(),
        "external_ids": {"tmdb": {"media_type": "tv", "id": 1399}},
        **over,
    }


@pytest.fixture
def setup(client, db):
    """A manager, a member with a season claim, and a trusted source."""
    db.add_all(
        [
            CatalogTitle(media_type="tv", tmdb_id=1399, title="Show"),
            CatalogSeason(series_id=1399, season_number=1),
        ]
    )
    make_user(db, "boss", role="admin")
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
    login(client, "boss")
    r = client.post("/api/sources", json={"name": "tracker", "label": "Tracker", "mode": "trusted"})
    return {"claim": claim.id, "token": r.json()["token"], "source": r.json()["id"]}


def ingest(client, token, *items):
    r = client.post(
        "/api/ingest/v1/sightings",
        json={"contract": "1.0", "sightings": list(items)},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200, r.text
    return r.json()


def claim_state(db, claim_id) -> str:
    db.expire_all()
    return db.get(Claim, claim_id).state


def count(db, model, *where) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where))


@pytest.fixture
def consumer():
    received: list[dict] = []
    events.register_consumer("recorder", received.append)
    yield received
    events.unregister_consumer("recorder")


# ---------------------------------------------------------------- worker


def test_worker_completes_and_delivers(client, db, setup, consumer):
    ingest(client, setup["token"], item(1))
    run_once()
    assert claim_state(db, setup["claim"]) == "completed"
    assert [e["type"] for e in consumer] == ["claim.completed"]
    assert consumer[0]["claim"]["id"] == setup["claim"]
    # A restart (another iteration) changes nothing and delivers nothing twice.
    run_once()
    assert len(consumer) == 1
    assert count(db, OutboxDelivery, OutboxDelivery.status == "delivered") == 1


def test_matching_error_is_retried_then_reviewed(client, db, setup, monkeypatch):
    ingest(client, setup["token"], item(1))

    def boom(db, sid):
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(queue, "process_sighting", boom)
    stats = queue.process_pending()
    assert stats.failed == 1
    db.expire_all()
    s = db.scalar(select(Sighting))
    assert (s.match_status, s.attempts) == ("pending", 1)
    assert "database hiccup" in s.last_error
    # Not due yet: nothing happens until the backoff passes.
    assert queue.process_pending().failed == 0

    for _ in range(queue.MAX_ATTEMPTS - 1):
        db.execute(text("UPDATE sighting SET next_attempt_at = now()"))
        db.commit()
        queue.process_pending()
    db.expire_all()
    s = db.scalar(select(Sighting))
    assert (s.match_status, s.match_reason, s.attempts) == ("unresolved", "error", 5)

    # Fixed: a manager matches it again.
    monkeypatch.undo()
    r = client.post(f"/api/sightings/{s.id}/rematch")
    assert r.json()["status"] == "pending"
    run_once()
    assert claim_state(db, setup["claim"]) == "completed"


def test_retry_delays():
    assert [queue.retry_delay(n).total_seconds() for n in (1, 2, 3)] == [30, 60, 120]
    assert events.retry_delay(1).total_seconds() == 30
    assert events.retry_delay(30) == timedelta(hours=6)


def test_failing_consumer_is_retried_and_then_failed(client, db, setup):
    calls = []

    def flaky(payload):
        calls.append(payload["event_id"])
        raise ConnectionError("tracker down")

    events.register_consumer("flaky", flaky)
    try:
        ingest(client, setup["token"], item(1))
        run_once()
        assert claim_state(db, setup["claim"]) == "completed"  # never undone
        d = db.scalar(select(OutboxDelivery))
        assert (d.status, d.attempts) == ("pending", 1)
        assert d.next_attempt_at > datetime.now(UTC)
        assert d.last_error == events.DELIVERY_ERROR

        db.execute(
            text("UPDATE outbox_delivery SET attempts = :n, next_attempt_at = now()"),
            {"n": events.MAX_ATTEMPTS - 1},
        )
        db.commit()
        events.deliver_due()
        db.expire_all()
        d = db.scalar(select(OutboxDelivery))
        assert d.status == "failed"
        assert len(set(calls)) == 1  # the same stable event id every time

        # Old databases can still have raw error text. It stays out of API responses.
        d.last_error = "legacy private diagnostic"
        db.get(Consumer, "flaky").last_error = "legacy private diagnostic"
        db.commit()
        failed = client.get("/api/deliveries").json()
        assert failed[0]["last_error"] == events.DELIVERY_ERROR
        assert [(f["consumer"], f["status"], f["title"]) for f in failed] == [
            ("flaky", "failed", "Show")
        ]
        (c,) = [c for c in client.get("/api/consumers").json() if c["name"] == "flaky"]
        assert c["failed"] == 1 and c["last_error"] == events.CONSUMER_ERROR

        # The tracker is back; the manager retries.
        events.register_consumer("flaky", lambda payload: None)
        assert client.post(f"/api/deliveries/{d.id}/retry").status_code == 204
        events.deliver_due()
        db.expire_all()
        assert db.scalar(select(OutboxDelivery)).status == "delivered"
        assert client.post(f"/api/deliveries/{d.id}/retry").status_code == 404
    finally:
        events.unregister_consumer("flaky")


def test_consumer_starts_from_when_it_was_enabled(client, db, setup):
    ingest(client, setup["token"], item(1))
    run_once()  # completed with no consumer enabled
    received = []
    events.register_consumer("late", received.append)
    try:
        run_once()
        assert received == []
        assert db.get(Consumer, "late") is not None
    finally:
        events.unregister_consumer("late")


def test_listed_consumer_that_is_not_installed(client, db, setup, monkeypatch):
    monkeypatch.setenv("ENC0RE_EXTENSIONS", "missing-one")
    from enc0re.config import get_config

    get_config.cache_clear()
    try:
        run_once()
        (c,) = client.get("/api/consumers").json()
        assert c["name"] == "missing-one" and c["enabled"] is True
        assert c["last_error"] == events.CONSUMER_ERROR
    finally:
        monkeypatch.delenv("ENC0RE_EXTENSIONS")
        get_config.cache_clear()


# ---------------------------------------------------------------- review


def test_review_list_dismiss_and_rematch(client, db, setup):
    ingest(
        client,
        setup["token"],
        item(1, hours=2),  # inside the tolerance window
        item(2, name="Show.S01E01.2160p-GRP"),  # ignored, not in review
    )
    run_once()
    page = client.get("/api/sightings").json()
    assert page["total"] == 1 and page["unresolved"] == 1
    (s,) = page["items"]
    assert (s["reason"], s["source"], s["source_mode"]) == (
        "tolerance_window",
        "tracker",
        "trusted",
    )
    assert s["message"].startswith("Published too close")
    assert s["claim"]["id"] == setup["claim"] and s["claim"]["member"] == "ann"
    assert s["release_name"] == PACK
    assert s["parsed"]["scope"] == "season"

    assert client.get("/api/sightings", params={"status": ""}).status_code == 422
    assert client.get("/api/sightings", params={"status": "all"}).json()["total"] == 2
    ignored = client.get("/api/sightings", params={"status": "ignored"}).json()
    assert [i["reason"] for i in ignored["items"]] == ["episode"]
    assert (
        client.get("/api/sightings", params={"q": "s01e01", "status": "ignored"}).json()["total"]
        == 1
    )

    r = client.post(f"/api/sightings/{s['id']}/dismiss", json={"reason": "uploaded early"})
    assert r.json()["status"] == "dismissed"
    assert r.json()["detail"] == "Dismissed by boss: uploaded early"
    assert client.get("/api/sightings").json()["unresolved"] == 0

    r = client.post(f"/api/sightings/{s['id']}/rematch")
    assert r.json()["status"] == "pending"
    run_once()
    assert client.get("/api/sightings").json()["items"][0]["reason"] == "tolerance_window"


def test_resolve_an_ambiguous_variant(client, db, setup):
    from enc0re.variants import AttributeDef, ProfileDef, ValueDef, apply_profile

    profile = ProfileDef(
        attributes=[
            AttributeDef(
                key="res", label="Resolution", values=[ValueDef(key="2160p", label="2160p")]
            ),
            AttributeDef(
                key="dr",
                label="Dynamic range",
                default="sdr",
                values=[
                    ValueDef(key="sdr", label="SDR"),
                    ValueDef(key="hdr10", label="HDR10"),
                    ValueDef(key="dv", label="Dolby Vision"),
                ],
            ),
        ],
        variants=[{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}],
    )
    apply_profile(db, profile, None)
    db.execute(
        update(Claim).where(Claim.id == setup["claim"]).values(variant_key="dr=hdr10|res=2160p")
    )
    db.commit()
    hdr = item(1, name="Show.S01.2160p.WEB-DL.HDR-GRP", evidence={"dynamic_range": ["dv", "hdr10"]})
    ingest(client, setup["token"], hdr)
    run_once()
    (s,) = client.get("/api/sightings").json()["items"]
    assert s["reason"] == "ambiguous_variant" and s["resolved"] is None
    url = f"/api/sightings/{s['id']}/resolve"

    def post(attributes, updated_at=s["updated_at"]):
        return client.post(url, json={"updated_at": updated_at, "attributes": attributes})

    assert post({"nope": "x"}).json()["detail"]["code"] == "unknown_attribute"
    assert post({"dr": "hlg"}).json()["detail"]["code"] == "unknown_value"
    assert post({"dr": None}).json()["detail"]["code"] == "value_required"
    assert post({"dr": "hdr10"}, T0.isoformat()).status_code == 409

    r = post({"dr": "hdr10"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["reason"]) == ("matched", "completed")
    assert out["resolved"] == {"attributes": {"dr": "hdr10"}} and out["confirmed_by"] == "boss"
    assert claim_state(db, setup["claim"]) == "completed"
    assert post({"dr": "dv"}, out["updated_at"]).json()["detail"]["code"] == "completed"


def test_source_change_clears_a_resolution(client, db, setup):
    ingest(client, setup["token"], item(1, hours=2))  # tolerance window: review
    run_once()
    (s,) = client.get("/api/sightings").json()["items"]
    r = client.post(
        f"/api/sightings/{s['id']}/resolve",
        json={"updated_at": s["updated_at"], "attributes": {"res": "2160p"}},
    )
    assert r.json()["resolved"] == {"attributes": {"res": "2160p"}}
    ingest(client, setup["token"], item(1, hours=2, url="https://example.test/1"))
    sighting = db.get(Sighting, s["id"])
    db.refresh(sighting)
    assert sighting.resolved_evidence is None and sighting.confirmed_at is None


def test_resolve_a_title_then_clear_it(client, db, setup):
    ingest(client, setup["token"], item(1, external_ids={}))
    run_once()
    (s,) = client.get("/api/sightings").json()["items"]
    assert s["reason"] == "no_external_ids"
    url = f"/api/sightings/{s['id']}/resolve"
    body = {"updated_at": s["updated_at"]}

    def post(**extra):
        return client.post(url, json={**body, **extra})

    assert post().json()["detail"]["code"] == "empty"
    assert post(title={"media_type": "tv", "tmdb_id": 9}).json()["detail"]["code"] == (
        "unknown_title"
    )
    assert post(title={"media_type": "movie", "tmdb_id": 1399}, season=1).status_code == 422

    out = post(title={"media_type": "tv", "tmdb_id": 1399}).json()
    assert (out["status"], out["reason"]) == ("matched", "completed")
    assert out["resolved"] == {"title": {"media_type": "tv", "tmdb_id": 1399}}
    history = db.scalars(
        select(ClaimEvent.reason).where(ClaimEvent.claim_id == setup["claim"])
    ).all()
    assert any("resolved by boss" in (note or "") for note in history)
    r = client.delete(url, params={"updated_at": out["updated_at"]})
    assert r.json()["detail"]["code"] == "completed"


def test_clear_a_resolution(client, db, setup):
    ingest(client, setup["token"], item(1, hours=2))  # tolerance window: review
    run_once()
    (s,) = client.get("/api/sightings").json()["items"]
    url = f"/api/sightings/{s['id']}/resolve"
    assert (
        client.delete(url, params={"updated_at": s["updated_at"]}).json()["detail"]["code"]
        == "not_resolved"
    )
    client.post(url, json={"updated_at": s["updated_at"], "attributes": {"res": "2160p"}})
    r = client.delete(url, params={"updated_at": s["updated_at"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["resolved"] is None and out["confirmed_by"] is None
    assert out["reason"] == "tolerance_window"


def test_clearing_keeps_an_earlier_confirmation(client, db, setup):
    ingest(client, setup["token"], item(1, hours=2))  # tolerance window: review
    run_once()
    (s,) = client.get("/api/sightings").json()["items"]
    boss = client.get("/api/session").json()["user"]["id"]
    db.execute(
        update(Sighting)
        .where(Sighting.id == s["id"])
        .values(confirmed_at=func.now(), confirmed_by=boss)
    )
    db.commit()
    url = f"/api/sightings/{s['id']}/resolve"
    out = client.post(url, json={"updated_at": s["updated_at"], "attributes": {"res": "2160p"}})
    assert out.json()["resolved_by"] == "boss", out.text
    out = client.delete(url, params={"updated_at": s["updated_at"]}).json()
    assert out["resolved"] is None and out["confirmed_by"] == "boss"


def test_observe_sources_and_settled_sightings_cant_be_resolved(client, db, setup):
    r = client.post("/api/sources", json={"name": "watch", "label": "Watch", "mode": "observe"})
    ingest(client, r.json()["token"], item(1, external_ids={}))
    ingest(client, setup["token"], item(2, name="Show.S02.2160p.WEB-DL-GRP"))  # matched
    run_once()
    every = client.get("/api/sightings", params={"status": "all"}).json()["items"]
    for s in every:
        r = client.post(
            f"/api/sightings/{s['id']}/resolve",
            json={"updated_at": s["updated_at"], "attributes": {"res": "2160p"}},
        )
        code = "observe_source" if s["source"] == "watch" else "not_in_review"
        assert r.status_code == 409 and r.json()["detail"]["code"] == code, s


def test_manual_completion_from_a_review_item(client, db, setup, consumer):
    ingest(client, setup["token"], item(1, hours=2))
    run_once()
    sid = client.get("/api/sightings").json()["items"][0]["id"]

    r = client.post(f"/api/claims/{setup['claim']}/complete", json={"reason": "  "})
    assert r.json()["detail"]["code"] == "reason_required"
    r = client.post(
        f"/api/claims/{setup['claim']}/complete",
        json={
            "reason": "Checked the upload log",
            "sighting_id": sid,
            "sighting_updated_at": db.get(Sighting, sid).updated_at.isoformat(),
        },
    )
    assert r.status_code == 200, r.text
    db.expire_all()
    claim = db.get(Claim, setup["claim"])
    assert (claim.state, claim.completion_mode, claim.close_reason) == (
        "completed",
        "manual",
        "Checked the upload log",
    )
    assert claim.completed_sighting_id == sid and claim.completed_release_id is not None
    ev = db.scalar(select(ClaimEvent).where(ClaimEvent.kind == "completed"))
    assert ev.actor_id == claim.closed_by_id and ev.reason == "Checked the upload log"
    s = db.get(Sighting, sid)
    assert (s.match_status, s.match_reason) == ("matched", "completed")

    run_once()
    assert consumer[0]["completion"] == {
        "mode": "manual",
        "reason": "Checked the upload log",
        "actor": "boss",
        "episode_count": None,
    }
    # Once only.
    r = client.post(f"/api/claims/{setup['claim']}/complete", json={"reason": "again"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_active"
    assert count(db, OutboxEvent) == 1
    # A completing sighting can't be dismissed or re-matched.
    assert client.post(f"/api/sightings/{sid}/dismiss", json={}).status_code == 409
    assert client.post(f"/api/sightings/{sid}/rematch").status_code == 409


def test_manual_completion_without_a_sighting(client, db, setup):
    r = client.post(f"/api/claims/{setup['claim']}/complete", json={"reason": "Posted by hand"})
    assert r.status_code == 200
    client.cookies.clear()
    login(client, "ann")
    body = client.get(f"/api/claims/{setup['claim']}").json()
    assert body["completion"]["mode"] == "manual" and body["completion"]["release_name"] is None
    assert body["close_reason"] == "Posted by hand"


@pytest.mark.parametrize("admin_only", [False, True])
def test_manual_completion_permission(client, db, setup, admin_only):
    make_user(db, "staff", role="manager")
    assert client.get("/api/group").json()["manual_completion_role"] == "manager"
    if admin_only:
        response = client.patch("/api/group", json={"manual_completion_role": "admin"})
        assert response.status_code == 200
        assert response.json()["manual_completion_role"] == "admin"

    client.cookies.clear()
    login(client, "staff")
    assert client.patch("/api/group", json={"manual_completion_role": "manager"}).status_code == 403
    path = f"/api/claims/{setup['claim']}/complete"
    response = client.post(path, json={"reason": "Checked the upload log"})
    if admin_only:
        assert response.status_code == 403
        assert claim_state(db, setup["claim"]) == "active"
        client.cookies.clear()
        login(client, "boss")
        response = client.post(path, json={"reason": "Checked the upload log"})
    assert response.status_code == 200, response.text
    assert claim_state(db, setup["claim"]) == "completed"


def test_member_requests_completion_and_manager_approves(client, db, setup):
    make_user(db, "staff", role="manager")
    cid = setup["claim"]
    path = f"/api/claims/{cid}/completion-request"
    decision = f"/api/claims/{cid}/completion-decision"
    assert client.post(path, json={"reason": "Another member's claim"}).status_code == 403

    client.cookies.clear()
    login(client, "ann")
    body = {"reason": "Uploaded the season pack", "release_url": "https://tracker.example/42"}
    assert client.post(path, json={**body, "release_url": "javascript:alert(1)"}).status_code == 422
    assert client.post(path, json={**body, "reason": "  "}).status_code == 422
    assert client.post(path, json=body).status_code == 204
    assert client.post(path, json=body).status_code == 409
    assert client.get("/api/me/claims").json()[0]["completion_request_pending"] is True
    assert claim_state(db, cid) == "active"
    assert count(db, OutboxEvent) == 0
    assert client.get("/api/completion-requests").status_code == 403

    client.cookies.clear()
    login(client, "staff")
    (item,) = client.get("/api/completion-requests").json()
    assert item["claim_id"] == cid and item["member"] == "ann"
    assert item["reason"] == body["reason"] and item["release_url"] == body["release_url"]
    approval = {"decision": "approve", "requested_at": item["requested_at"]}

    client.cookies.clear()
    login(client, "ann")
    assert client.post(decision, json=approval).status_code == 403
    client.cookies.clear()
    login(client, "staff")
    assert client.post(decision, json=approval).status_code == 204
    assert client.post(decision, json=approval).status_code == 409
    assert client.get("/api/completion-requests").json() == []
    assert claim_state(db, cid) == "completed"
    claim = db.get(Claim, cid)
    assert claim.completion_mode == "manual" and claim.close_reason == body["reason"]
    assert claim.completion_requested_at is None
    assert count(db, OutboxEvent) == 1


def test_admin_only_can_decline_and_stale_decisions_are_rejected(client, db, setup):
    make_user(db, "staff", role="manager")
    assert client.patch("/api/group", json={"manual_completion_role": "admin"}).status_code == 200
    cid = setup["claim"]
    path = f"/api/claims/{cid}/completion-request"
    decision = f"/api/claims/{cid}/completion-decision"
    client.cookies.clear()
    login(client, "ann")
    assert client.post(path, json={"reason": "Uploaded"}).status_code == 204

    client.cookies.clear()
    login(client, "boss")
    (item,) = client.get("/api/completion-requests").json()
    rejection = {
        "decision": "decline",
        "requested_at": item["requested_at"],
        "reason": "Please provide the release link.",
    }
    client.cookies.clear()
    login(client, "staff")
    assert client.get("/api/completion-requests").status_code == 403
    assert client.post(decision, json=rejection).status_code == 403
    assert client.post(decision, json={**rejection, "decision": "approve"}).status_code == 403

    client.cookies.clear()
    login(client, "boss")
    assert client.post(decision, json={**rejection, "reason": " "}).status_code == 422
    assert client.post(decision, json=rejection).status_code == 204
    assert claim_state(db, cid) == "active"
    notice = db.scalar(select(InboxNotice).where(InboxNotice.kind == "claims.completion_declined"))
    assert rejection["reason"] in notice.message
    assert count(db, OutboxEvent) == 0

    client.cookies.clear()
    login(client, "ann")
    assert client.get("/api/me/claims").json()[0]["completion_request_pending"] is False
    assert (
        client.post(
            path, json={"reason": "Uploaded", "release_url": "https://tracker.example/42"}
        ).status_code
        == 204
    )
    client.cookies.clear()
    login(client, "boss")
    assert client.post(decision, json={**rejection, "decision": "approve"}).status_code == 409
    (new_item,) = client.get("/api/completion-requests").json()
    assert (
        client.post(
            decision, json={"decision": "approve", "requested_at": new_item["requested_at"]}
        ).status_code
        == 204
    )


def test_changing_group_tags_rematches(client, db, setup):
    set_setting(db, "matching.group_tags", [])
    db.commit()
    ingest(client, setup["token"], item(1))
    run_once()
    assert client.get("/api/sightings").json()["items"][0]["reason"] == "group_tags_unset"
    r = client.patch("/api/group", json={"group_tags": [" GRP ", "grp2"]})
    assert r.json()["group_tags"] == ["GRP", "grp2"]
    run_once()
    assert claim_state(db, setup["claim"]) == "completed"


def test_untagged_names_can_be_ignored(client, db, setup):
    ingest(client, setup["token"], item(1, name="Show.S01.2160p.WEB-DL"))
    run_once()
    assert client.get("/api/sightings").json()["items"][0]["reason"] == "no_group"
    assert client.get("/api/group").json()["untagged"] == "review"
    assert client.patch("/api/group", json={"untagged": "drop"}).status_code == 422
    assert client.patch("/api/group", json={"untagged": "ignore"}).json()["untagged"] == "ignore"
    run_once()  # changing it matches what waits in review again
    page = client.get("/api/sightings", params={"status": "ignored"}).json()
    assert [i["reason"] for i in page["items"]] == ["no_group"]
    assert client.get("/api/sightings").json()["unresolved"] == 0


def bulk(client, **body):
    preview = client.post("/api/sightings/bulk", json={**body, "dry_run": True})
    assert preview.status_code == 200, preview.text
    n = preview.json()["count"]
    r = client.post("/api/sightings/bulk", json={**body, "expected": n})
    assert r.status_code == 200, r.text
    return r.json()["count"]


def test_bulk_dismiss_by_reason_and_text(client, db, setup):
    ingest(
        client,
        setup["token"],
        item(1, name="Other.Show.1997.NTSC.DVD5"),
        item(2, name="Other.Show.2160p.UHD.BluRay"),
        item(3, hours=2),  # tolerance window: another reason
    )
    run_once()
    page = client.get("/api/sightings").json()
    assert [(r["code"], r["count"]) for r in page["reasons"]] == [
        ("no_group", 2),
        ("tolerance_window", 1),
    ]
    assert page["reasons"][0]["label"] == "The release name has no group tag."
    narrowed = client.get("/api/sightings", params={"reason": "no_group"}).json()
    assert narrowed["total"] == 2 and narrowed["reasons"] == page["reasons"]

    # The count from the preview must still hold.
    body = {"action": "dismiss", "reason": "no_group", "q": "dvd5", "note": "not ours"}
    r = client.post("/api/sightings/bulk", json={**body, "expected": 5})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "selection_changed"
    assert client.post("/api/sightings/bulk", json=body).status_code == 409
    assert bulk(client, **body) == 1
    dismissed = client.get("/api/sightings", params={"status": "dismissed"}).json()["items"]
    assert [d["raw_name"] for d in dismissed] == ["Other.Show.1997.NTSC.DVD5"]
    assert dismissed[0]["detail"] == "Dismissed by boss: not ours"
    assert bulk(client, action="dismiss", reason="no_group") == 1
    assert [r["code"] for r in client.get("/api/sightings").json()["reasons"]] == [
        "tolerance_window"
    ]

    entries = client.get("/api/activity").json()
    entries = entries["items"] if isinstance(entries, dict) else entries
    assert any(e["action"] == "sighting.bulk_dismissed" for e in entries)


def test_bulk_rematch_and_completed_sightings_are_left_alone(client, db, setup):
    ingest(client, setup["token"], item(1), item(2, hours=2))
    run_once()
    assert claim_state(db, setup["claim"]) == "completed"
    # Item 1 completed the claim; it is never reopened.
    assert bulk(client, action="rematch", status="all") == 1
    run_once()
    statuses = {
        i["source_item_id"]: (i["status"], i["reason"])
        for i in client.get("/api/sightings", params={"status": "all"}).json()["items"]
    }
    assert statuses["1"] == ("matched", "completed")


def test_bulk_resolve_attributes(client, db, setup):
    from enc0re.variants import AttributeDef, ProfileDef, ValueDef, apply_profile

    profile = ProfileDef(
        attributes=[
            AttributeDef(
                key="res",
                label="Resolution",
                values=[ValueDef(key="2160p", label="2160p"), ValueDef(key="1080p", label="1080p")],
            )
        ],
        variants=[{"res": "2160p"}, {"res": "1080p"}],
    )
    apply_profile(db, profile, None)
    db.commit()
    names = ["Show.S01.WEB-DL-GRP", "Show.S01.BluRay-GRP"]  # no resolution in the name
    ingest(client, setup["token"], *(item(i, name=n) for i, n in enumerate(names)))
    run_once()
    (reason,) = [r["code"] for r in client.get("/api/sightings").json()["reasons"]]
    body = {"action": "resolve", "reason": reason}
    assert client.post("/api/sightings/bulk", json={**body, "dry_run": True}).status_code == 422
    bad = {**body, "attributes": {"res": "720p"}, "dry_run": True}
    assert client.post("/api/sightings/bulk", json=bad).json()["detail"]["code"] == "unknown_value"
    assert bulk(client, **body, attributes={"res": "2160p"}) == 2
    run_once()
    items = client.get("/api/sightings", params={"status": "all"}).json()["items"]
    assert {i["resolved"]["attributes"]["res"] for i in items} == {"2160p"}
    assert {i["confirmed_by"] for i in items} == {"boss"}
    assert claim_state(db, setup["claim"]) == "completed"


def test_tolerance_setting(client, setup):
    r = client.patch("/api/group", json={"tolerance_hours": 1.5})
    assert r.json()["tolerance_hours"] == 1.5


def test_catalog_refresh_interval(client, setup, db):
    assert client.get("/api/group").json()["catalog_refresh_hours"] == 6
    assert client.patch("/api/group", json={"catalog_refresh_hours": 0}).status_code == 422
    assert client.patch("/api/group", json={"catalog_refresh_hours": 169}).status_code == 422
    assert (
        client.patch("/api/group", json={"catalog_refresh_hours": 2}).json()[
            "catalog_refresh_hours"
        ]
        == 2
    )

    # The worker follows it: due 2 hours after the last successful copy.
    done = datetime(2026, 1, 1, tzinfo=UTC)
    db.execute(
        update(CatalogSyncState)
        .where(CatalogSyncState.id == 1)
        .values(requested_at=None, last_success_at=done, last_error_at=None)
    )
    db.commit()
    assert not catalog_refresh_due(done + timedelta(hours=1, minutes=59))
    assert catalog_refresh_due(done + timedelta(hours=2))


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/api/sightings"),
        ("post", "/api/sightings/1/dismiss"),
        ("post", "/api/sightings/1/rematch"),
        ("post", "/api/sightings/1/resolve"),
        ("post", "/api/sightings/bulk"),
        ("post", "/api/claims/1/complete"),
        ("get", "/api/consumers"),
        ("get", "/api/deliveries"),
        ("post", "/api/deliveries/1/retry"),
    ],
)
def test_review_needs_a_manager(client, db, method, path):
    make_user(db, "ann")
    assert getattr(client, method)(path, headers={"X-CSRF-Token": "x"}).status_code == 401
    login(client, "ann")
    kwargs = {"json": {"reason": "x"}} if method == "post" else {}
    assert getattr(client, method)(path, **kwargs).status_code == 403
