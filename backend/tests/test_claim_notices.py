"""Inbox notices to a claim's owner: expiry reminder, expiry, and staff actions."""

from datetime import timedelta

import pytest
from sqlalchemy import select, text

from enc0re.models import CatalogTitle, InboxNotice
from enc0re.worker.main import expire_claims
from tests.conftest import login, make_user

MOVIE = {"media_type": "movie", "tmdb_id": 100, "variant_key": "res=1080p"}


@pytest.fixture
def catalog(db):
    db.add(CatalogTitle(media_type="movie", tmdb_id=100, title="The Movie"))
    db.commit()


def setup_group(client, db, **settings):
    """boss (admin) sets the group up; ann is signed in and claims the movie."""
    make_user(db, "boss", role="admin")
    make_user(db, "ann")
    login(client, "boss")
    if settings:
        assert client.patch("/api/group", json=settings).status_code == 200
    as_user(client, "ann")
    return client.post("/api/claims", json=MOVIE).json()["id"]


def as_user(client, name):
    client.cookies.clear()
    login(client, name)


def expires_in(db, claim_id, **delta):
    db.execute(
        text("UPDATE claim SET expires_at = now() + make_interval(secs => :s) WHERE id = :id"),
        {"s": timedelta(**delta).total_seconds(), "id": claim_id},
    )
    db.commit()


def notices(db):
    db.expire_all()
    return list(db.scalars(select(InboxNotice).order_by(InboxNotice.id)))


def kinds(db):
    return [n.kind for n in notices(db)]


def test_reminder_is_sent_once_per_deadline(client, db, catalog):
    cid = setup_group(client, db, lifetime_days=10, reminder_days=3)
    expire_claims()
    assert kinds(db) == []  # 10 days out: outside the window

    expires_in(db, cid, days=2)
    expire_claims()
    expire_claims()
    [notice] = notices(db)
    assert notice.kind == "claims.expiring"
    assert "The Movie · 1080p" in notice.message and "Renew" in notice.message

    # Renewing moves the deadline, so the next approach reminds again.
    assert client.post(f"/api/claims/{cid}/renew").status_code == 200
    expire_claims()
    assert kinds(db) == ["claims.expiring"]
    expires_in(db, cid, days=1)
    expire_claims()
    assert kinds(db) == ["claims.expiring", "claims.expiring"]


def test_no_reminder_when_the_window_is_zero(client, db, catalog):
    cid = setup_group(client, db, lifetime_days=10, reminder_days=0)
    expires_in(db, cid, hours=1)
    expire_claims()
    assert kinds(db) == []


def test_expired_claim_notifies_the_owner_without_a_late_reminder(client, db, catalog):
    cid = setup_group(client, db, lifetime_days=10, reminder_days=3)
    expires_in(db, cid, seconds=-1)
    expire_claims()
    [notice] = notices(db)
    assert notice.kind == "claims.expired" and notice.recipient_id is not None
    assert "open for anyone to claim" in notice.message


def test_manager_extension_notifies_and_rearms_the_reminder(client, db, catalog):
    cid = setup_group(client, db, lifetime_days=10, reminder_days=3)
    expires_in(db, cid, days=2)
    expire_claims()
    as_user(client, "boss")
    r = client.post(f"/api/claims/{cid}/extend", json={"days": 1, "reason": "Holiday"})
    assert r.status_code == 200
    assert kinds(db) == ["claims.expiring", "claims.extended"]
    assert notices(db)[-1].message.endswith("Reason: Holiday")
    # Still inside the window after a one-day extension: reminded again.
    expire_claims()
    assert kinds(db) == ["claims.expiring", "claims.extended", "claims.expiring"]


def test_manager_cancel_notifies_with_reason_but_owner_cancel_does_not(client, db, catalog):
    cid = setup_group(client, db)
    as_user(client, "boss")
    assert client.post(f"/api/claims/{cid}/cancel", json={"reason": "Inactive"}).status_code == 200
    [notice] = notices(db)
    assert notice.kind == "claims.canceled"
    assert notice.message == "boss canceled your claim on The Movie · 1080p. Reason: Inactive"

    as_user(client, "ann")
    cid = client.post("/api/claims", json=MOVIE).json()["id"]
    assert client.post(f"/api/claims/{cid}/cancel", json={}).status_code == 200
    assert kinds(db) == ["claims.canceled"]


def test_manager_edit_and_delete_notify(client, db, catalog):
    cid = setup_group(client, db)
    as_user(client, "boss")
    r = client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p"})
    assert r.status_code == 200
    assert client.delete(f"/api/claims/{cid}").status_code == 204
    edited, deleted = notices(db)
    assert edited.kind == "claims.edited" and "1080p → 2160p" in edited.message
    assert deleted.kind == "claims.deleted" and "active claim on The Movie" in deleted.message


def test_owner_edit_and_delete_send_nothing(client, db, catalog):
    cid = setup_group(client, db)
    assert client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p"}).status_code == 200
    assert client.delete(f"/api/claims/{cid}").status_code == 204
    assert kinds(db) == []


def test_manual_completion_notifies(client, db, catalog):
    cid = setup_group(client, db)
    as_user(client, "boss")
    r = client.post(f"/api/claims/{cid}/complete", json={"reason": "Uploaded elsewhere"})
    assert r.status_code == 200
    [notice] = notices(db)
    assert notice.kind == "claims.completed"
    assert notice.message.endswith("complete. Reason: Uploaded elsewhere")


def test_claim_notices_show_in_the_owners_inbox(client, db, catalog):
    cid = setup_group(client, db)
    as_user(client, "boss")
    client.post(f"/api/claims/{cid}/cancel", json={"reason": "Inactive"})
    assert client.get("/api/inbox").json()["total"] == 0
    as_user(client, "ann")
    assert client.get("/api/inbox/counts").json()["unread"] == 1
