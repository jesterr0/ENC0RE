"""Editing and deleting claims, and the owner's private notes."""

import pytest
from sqlalchemy import select

from enc0re.models import ActivityEntry, Claim, ClaimEvent, OutboxEvent, User
from enc0re.variants import ProfileDef, apply_profile
from tests.conftest import login
from tests.test_claims import MOVIE, SEASON, as_member, catalog, claim  # noqa: F401

pytestmark = pytest.mark.usefixtures("catalog")


def switch(client, db, name, role="member"):
    client.cookies.clear()
    if db.scalar(select(User).where(User.username == name)):
        login(client, name)
    else:
        as_member(client, db, name, role)


# ---------------------------------------------------------------- notes


def test_notes_are_private_to_the_owner(client, db):
    as_member(client, db)
    r = claim(client, MOVIE, notes="  Use the 2019 remaster  ")
    assert r.status_code == 201 and r.json()["notes"] == "Use the 2019 remaster"
    cid = r.json()["id"]
    assert client.get("/api/me/claims").json()[0]["notes"] == "Use the 2019 remaster"
    assert client.get(f"/api/claims/{cid}").json()["notes"] == "Use the 2019 remaster"

    switch(client, db, "boss", "manager")
    assert client.get(f"/api/claims/{cid}").json()["notes"] is None
    page = client.get("/api/titles/movie/100/history").json()
    assert page["claims"][0]["notes"] is None
    assert client.get("/api/claims/active").json()[0]["notes"] is None
    # A manager can't write them either.
    r = client.patch(f"/api/claims/{cid}", json={"notes": "mine"})
    assert r.status_code == 403


def test_notes_length_and_clearing(client, db):
    as_member(client, db)
    assert claim(client, MOVIE, notes="x" * 1001).status_code == 422
    cid = claim(client, MOVIE, notes="first").json()["id"]
    r = client.patch(f"/api/claims/{cid}", json={"notes": "second"})
    assert r.status_code == 200 and r.json()["notes"] == "second"
    r = client.patch(f"/api/claims/{cid}", json={"notes": "   "})
    assert r.json()["notes"] is None
    # Notes only: no history entry.
    kinds = db.scalars(select(ClaimEvent.kind).where(ClaimEvent.claim_id == cid)).all()
    assert kinds == ["created"]


# ---------------------------------------------------------------- edit


def test_owner_changes_variant_and_season(client, db):
    as_member(client, db)
    cid = claim(client, SEASON).json()["id"]
    r = client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p", "season_number": 1})
    assert r.status_code == 200, r.text
    assert r.json()["variant_key"] == "res=2160p" and r.json()["season_number"] == 1
    event = db.scalar(select(ClaimEvent).where(ClaimEvent.kind == "edited"))
    assert event.reason == "Season 2 · 1080p → Season 1 · 2160p"
    # The old unit of work is free again.
    assert claim(client, SEASON).status_code == 201
    # A member's own edit isn't in the managers' log.
    assert db.scalar(select(ActivityEntry).where(ActivityEntry.action == "claim.edited")) is None


def test_edit_keeps_qualifiers_with_the_variant(client, db):
    d = {
        "attributes": [
            {"key": "res", "label": "Resolution", "values": [{"key": "1080p", "label": "1080p"}]}
        ],
        "variants": [{"res": "1080p"}],
        "qualifiers": [
            {"key": "cut", "label": "Cut", "values": [{"key": "directors", "label": "DC"}]}
        ],
    }
    apply_profile(db, ProfileDef.model_validate(d), None)
    db.commit()
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    r = client.patch(
        f"/api/claims/{cid}", json={"variant_key": "res=1080p", "qualifiers": {"cut": "directors"}}
    )
    assert r.status_code == 200, r.text
    assert r.json()["variant_key"] == "cut=directors|res=1080p"
    assert r.json()["variant_label"] == "1080p · DC"


def test_edit_runs_the_claim_rules(client, db):
    as_member(client, db)
    mine = claim(client, MOVIE).json()["id"]
    switch(client, db, "bob")
    claim(client, MOVIE, variant_key="res=2160p")
    switch(client, db, "ann")
    # Someone else holds it.
    r = client.patch(f"/api/claims/{mine}", json={"variant_key": "res=2160p"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "taken"
    # Not in the profile.
    r = client.patch(f"/api/claims/{mine}", json={"variant_key": "res=720p"})
    assert r.status_code == 422
    # A season TMDB doesn't list needs the same confirmation as a new claim.
    sid = claim(client, SEASON).json()["id"]
    r = client.patch(f"/api/claims/{sid}", json={"season_number": 9})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "season_not_listed"
    r = client.patch(f"/api/claims/{sid}", json={"season_number": 9, "confirm_unlisted": True})
    assert r.status_code == 200
    # Only active claims change their work.
    client.post(f"/api/claims/{mine}/cancel", json={})
    r = client.patch(f"/api/claims/{mine}", json={"variant_key": "res=2160p"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_active"


def test_edit_at_the_limit_is_allowed(client, db):
    client.cookies.clear()
    as_member(client, db, "boss", "manager")
    client.patch("/api/group", json={"active_limit": 1})
    switch(client, db, "ann")
    cid = claim(client, MOVIE).json()["id"]
    r = client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p"})
    assert r.status_code == 200, r.text


def test_edit_permissions(client, db):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    switch(client, db, "bob")
    assert client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p"}).status_code == 403
    switch(client, db, "boss", "manager")
    r = client.patch(f"/api/claims/{cid}", json={"variant_key": "res=2160p"})
    assert r.status_code == 200
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "claim.edited"))
    assert entry.details["change"] == "1080p → 2160p" and entry.details["owner"] == "ann"
    assert client.patch("/api/claims/9999", json={}).status_code == 404


# ---------------------------------------------------------------- delete


def test_owner_deletes_own_claim(client, db):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    switch(client, db, "bob")
    assert client.delete(f"/api/claims/{cid}").status_code == 403
    switch(client, db, "ann")
    assert client.delete(f"/api/claims/{cid}").status_code == 204
    assert db.get(Claim, cid) is None
    assert client.delete(f"/api/claims/{cid}").status_code == 404
    # Consumers hear of it as a cancellation.
    canceled = db.scalar(select(OutboxEvent).where(OutboxEvent.type == "claim.canceled"))
    assert canceled.payload["cancellation"]["reason"] == "Claim deleted."
    # Free to claim again.
    assert claim(client, MOVIE).status_code == 201


def test_completed_claims_are_for_managers_to_delete(client, db):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    db.execute(Claim.__table__.update().where(Claim.id == cid).values(state="completed"))
    db.commit()
    r = client.delete(f"/api/claims/{cid}")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "completed"
    switch(client, db, "boss", "manager")
    assert client.delete(f"/api/claims/{cid}").status_code == 204
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "claim.deleted"))
    assert entry.details["owner"] == "ann" and entry.details["state"] == "completed"
    # No cancellation for a claim that was already closed.
    assert db.scalar(select(OutboxEvent).where(OutboxEvent.type == "claim.canceled")) is None
