"""Milestone 2.4: claim lifetime, renewal, manager extension, and expiry."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from enc0re.models import CatalogTitle, Claim, ClaimEvent
from enc0re.worker.main import expire_claims
from tests.conftest import login, make_user

MOVIE = {"media_type": "movie", "tmdb_id": 100, "variant_key": "res=1080p"}


@pytest.fixture
def catalog(db):
    db.add(CatalogTitle(media_type="movie", tmdb_id=100, title="The Movie"))
    db.commit()


def setup_group(client, db, **settings):
    make_user(db, "boss", role="admin")
    make_user(db, "ann")
    login(client, "boss")
    if settings:
        assert client.patch("/api/group", json=settings).status_code == 200
    client.cookies.clear()
    login(client, "ann")


def backdate(db, claim_id, **delta):
    db.execute(
        text("UPDATE claim SET expires_at = now() - make_interval(secs => :s) WHERE id = :id"),
        {"s": timedelta(**delta).total_seconds(), "id": claim_id},
    )
    db.commit()


def events(db, claim_id):
    return list(
        db.scalars(
            select(ClaimEvent.kind).where(ClaimEvent.claim_id == claim_id).order_by(ClaimEvent.id)
        )
    )


def test_no_lifetime_means_no_expiry(client, db, catalog):
    setup_group(client, db)
    c = client.post("/api/claims", json=MOVIE).json()
    assert c["expires_at"] is None and c["expiring_soon"] is False
    r = client.post(f"/api/claims/{c['id']}/renew")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "no_lifetime"


def test_lifetime_sets_expiry_and_reminder(client, db, catalog):
    setup_group(client, db, lifetime_days=10, reminder_days=3)
    c = client.post("/api/claims", json=MOVIE).json()
    expires = datetime.fromisoformat(c["expires_at"])
    assert timedelta(days=9, hours=23) < expires - datetime.now(UTC) <= timedelta(days=10)
    assert c["expiring_soon"] is False

    backdate(db, c["id"], days=-2)  # expires in 2 days: inside the 3-day reminder
    mine = client.get("/api/me/claims").json()
    assert mine[0]["expiring_soon"] is True


def test_renew_restarts_lifetime(client, db, catalog):
    setup_group(client, db, lifetime_days=10)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    backdate(db, cid, days=-1)
    r = client.post(f"/api/claims/{cid}/renew")
    assert r.status_code == 200
    body = r.json()
    assert body["renewed_at"] is not None
    assert datetime.fromisoformat(body["expires_at"]) - datetime.now(UTC) > timedelta(days=9)
    assert events(db, cid) == ["created", "renewed"]


def test_only_owner_renews(client, db, catalog):
    setup_group(client, db, lifetime_days=10)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    client.cookies.clear()
    login(client, "boss")
    assert client.post(f"/api/claims/{cid}/renew").status_code == 403


def test_lifetime_change_is_prospective(client, db, catalog):
    setup_group(client, db)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    client.cookies.clear()
    login(client, "boss")
    client.patch("/api/group", json={"lifetime_days": 1})
    assert db.scalar(select(Claim.expires_at).where(Claim.id == cid)) is None
    assert expire_claims() == 0


def test_worker_expires_overdue_claims_and_frees_work(client, db, catalog):
    setup_group(client, db, lifetime_days=5)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    assert expire_claims() == 0

    backdate(db, cid, minutes=1)
    assert expire_claims() == 1
    assert expire_claims() == 0  # idempotent

    db.expire_all()
    claim = db.get(Claim, cid)
    assert claim.state == "expired" and claim.closed_at is not None
    assert claim.closed_by_id is None and "expiry" in claim.close_reason
    assert events(db, cid) == ["created", "expired"]

    # History stays; the variant is claimable again, also by the same member.
    assert client.get("/api/me/claims").json() == []
    assert client.post("/api/claims", json=MOVIE).status_code == 201


def test_renew_after_expiry_is_refused(client, db, catalog):
    setup_group(client, db, lifetime_days=5)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    backdate(db, cid, minutes=1)
    expire_claims()
    r = client.post(f"/api/claims/{cid}/renew")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_active"


def test_manager_extends_with_reason(client, db, catalog):
    setup_group(client, db, lifetime_days=5)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    assert (
        client.post(f"/api/claims/{cid}/extend", json={"days": 3, "reason": "x"}).status_code == 403
    )

    client.cookies.clear()
    login(client, "boss")
    r = client.post(f"/api/claims/{cid}/extend", json={"days": 3, "reason": " "})
    assert r.status_code == 422

    before = db.scalar(select(Claim.expires_at).where(Claim.id == cid))
    r = client.post(f"/api/claims/{cid}/extend", json={"days": 3, "reason": "Travelling"})
    assert r.status_code == 200
    after = datetime.fromisoformat(r.json()["expires_at"])
    assert after - before == timedelta(days=3)

    # An overdue claim extends from now, not from its old deadline.
    backdate(db, cid, days=30)
    r = client.post(f"/api/claims/{cid}/extend", json={"days": 2, "reason": "Grace"})
    remaining = datetime.fromisoformat(r.json()["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=1, hours=23) < remaining <= timedelta(days=2)

    reasons = db.scalars(
        select(ClaimEvent.reason).where(ClaimEvent.claim_id == cid, ClaimEvent.kind == "extended")
    ).all()
    assert reasons == ["Travelling", "Grace"]


def test_manager_active_list_sorted_by_expiry(client, db, catalog):
    db.add(CatalogTitle(media_type="movie", tmdb_id=101, title="Second"))
    db.commit()
    setup_group(client, db)
    first = client.post("/api/claims", json=MOVIE).json()["id"]  # never expires
    client.cookies.clear()
    login(client, "boss")
    client.patch("/api/group", json={"lifetime_days": 7})
    client.cookies.clear()
    login(client, "ann")
    second = client.post("/api/claims", json={**MOVIE, "tmdb_id": 101}).json()["id"]

    assert client.get("/api/claims/active").status_code == 403
    client.cookies.clear()
    login(client, "boss")
    assert [c["id"] for c in client.get("/api/claims/active").json()] == [second, first]


def test_cancel_and_create_are_audited(client, db, catalog):
    setup_group(client, db)
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    client.post(f"/api/claims/{cid}/cancel", json={"reason": "changed my mind"})
    rows = db.execute(
        select(ClaimEvent.kind, ClaimEvent.reason)
        .where(ClaimEvent.claim_id == cid)
        .order_by(ClaimEvent.id)
    ).all()
    assert [tuple(r) for r in rows] == [("created", None), ("canceled", "changed my mind")]


def set_group(client, **settings):
    client.cookies.clear()
    login(client, "boss")
    assert client.patch("/api/group", json=settings).status_code == 200
    client.cookies.clear()
    login(client, "ann")


def test_clearing_the_lifetime_drops_active_deadlines(client, db, catalog):
    setup_group(client, db, lifetime_days=10, reminder_days=3)
    c = client.post("/api/claims", json=MOVIE).json()
    backdate(db, c["id"], hours=1)
    set_group(client, lifetime_days=None)
    claim = client.get("/api/me/claims").json()[0]
    assert claim["expires_at"] is None and claim["expiring_soon"] is False
    assert expire_claims() == 0
    db.expire_all()
    assert db.get(Claim, c["id"]).state == "active"


def test_changing_the_lifetime_keeps_active_deadlines(client, db, catalog):
    setup_group(client, db, lifetime_days=10)
    c = client.post("/api/claims", json=MOVIE).json()
    set_group(client, lifetime_days=30)
    claim = client.get("/api/me/claims").json()[0]
    assert claim["expires_at"] == c["expires_at"]
