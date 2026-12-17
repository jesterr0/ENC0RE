"""Personal API tokens and the read API v1 (docs/scope/api-tokens.md, docs/reference/contracts/read-api.md)."""

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from enc0re.auth.tokens import MAX_PER_MEMBER
from enc0re.models import ApiToken, CatalogSeason, CatalogTitle, Claim, Release
from enc0re.settings import set_setting
from enc0re.web.security import LOGIN_FAILURES
from tests.conftest import login, make_user

SEASON = {"media_type": "tv", "tmdb_id": 100, "season_number": 2, "variant_key": "res=1080p"}
MOVIE = {"media_type": "movie", "tmdb_id": 100, "variant_key": "res=1080p"}


@pytest.fixture
def catalog(db):
    db.add_all(
        [
            CatalogTitle(media_type="movie", tmdb_id=100, title="The Movie"),
            CatalogTitle(media_type="tv", tmdb_id=100, title="The Show", imdb_id="tt0000100"),
            CatalogSeason(series_id=100, season_number=1, name="Season 1"),
            CatalogSeason(series_id=100, season_number=2, name="Season 2"),
        ]
    )
    db.commit()


def switch(client: TestClient, username: str) -> None:
    """Log in as another member on the same client."""
    client.cookies.clear()
    login(client, username)


def new_token(client: TestClient, name: str = "uploader") -> dict:
    r = client.post("/api/account/tokens", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def anon(client) -> TestClient:
    """A second client with no cookie, as an external tool would be."""
    with TestClient(client.app) as c:
        yield c


# ---------------------------------------------------------------- tokens


def test_token_is_shown_once_and_only_its_hash_is_stored(client, db):
    make_user(db, "ann")
    login(client, "ann")
    created = new_token(client, "my uploader")
    token = created["token"]
    assert token.startswith("pt_") and len(token) > 40
    assert created["name"] == "my uploader" and created["last_used_at"] is None

    listed = client.get("/api/account/tokens").json()
    assert listed == [{k: v for k, v in created.items() if k != "token"}]
    assert token not in client.get("/api/account/tokens").text

    row = db.scalar(select(ApiToken))
    assert row.token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token not in repr(vars(row))


def test_token_names_and_the_limit(client, db):
    make_user(db, "ann")
    login(client, "ann")
    assert client.post("/api/account/tokens", json={"name": "  "}).status_code == 422
    assert client.post("/api/account/tokens", json={"name": "x" * 65}).status_code == 422
    for i in range(MAX_PER_MEMBER):
        new_token(client, f"t{i}")
    r = client.post("/api/account/tokens", json={"name": "one more"})
    assert r.status_code == 409
    assert str(MAX_PER_MEMBER) in r.json()["detail"]


def test_token_routes_need_a_session_and_csrf(client, anon, db):
    assert anon.get("/api/account/tokens").status_code == 401
    make_user(db, "ann")
    login(client, "ann")
    r = client.post("/api/account/tokens", json={"name": "x"}, headers={"X-CSRF-Token": "wrong"})
    assert r.status_code == 403


def test_last_used_is_recorded(client, anon, db):
    make_user(db, "ann")
    login(client, "ann")
    token = new_token(client)["token"]
    assert anon.get("/api/v1/me", headers=bearer(token)).status_code == 200
    (listed,) = client.get("/api/account/tokens").json()
    assert listed["last_used_at"] is not None
    # Token use counts as being seen.
    from enc0re.models import User

    db.expire_all()
    ann = db.query(User).filter_by(username="ann").one()
    assert ann.last_seen_at is not None and ann.last_seen_at >= ann.last_login_at


def test_required_enrollment_applies_to_existing_tokens(client, anon, db):
    ann = make_user(db, "ann")
    login(client, "ann")
    headers = bearer(new_token(client)["token"])
    assert anon.get("/api/v1/me", headers=headers).status_code == 200

    set_setting(db, "auth.require_two_factor", "everyone", actor_id=ann.id)
    db.commit()
    response = anon.get("/api/v1/me", headers=headers)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "two_factor_setup_required"


def test_revoke_takes_effect_on_the_next_request(client, anon, db):
    make_user(db, "ann")
    login(client, "ann")
    keep, drop = new_token(client, "keep"), new_token(client, "drop")
    assert anon.get("/api/v1/me", headers=bearer(drop["token"])).status_code == 200
    assert client.delete(f"/api/account/tokens/{drop['id']}").status_code == 204
    assert anon.get("/api/v1/me", headers=bearer(drop["token"])).status_code == 401
    assert anon.get("/api/v1/me", headers=bearer(keep["token"])).status_code == 200
    assert client.delete(f"/api/account/tokens/{drop['id']}").status_code == 404


def test_members_cannot_revoke_each_others_tokens(client, anon, db):
    make_user(db, "ann")
    make_user(db, "bob")
    login(client, "ann")
    ann = new_token(client)
    switch(client, "bob")
    assert client.delete(f"/api/account/tokens/{ann['id']}").status_code == 404
    assert client.get("/api/account/tokens").json() == []
    assert (
        client.get(f"/api/members/{db.scalar(select(ApiToken.user_id))}/tokens").status_code == 403
    )
    assert anon.get("/api/v1/me", headers=bearer(ann["token"])).status_code == 200


def test_admins_see_and_revoke_members_tokens(client, anon, db):
    ann = make_user(db, "ann")
    make_user(db, "boss", role="admin")
    login(client, "ann")
    created = new_token(client)
    switch(client, "boss")
    members = {m["username"]: m for m in client.get("/api/members").json()}
    assert members["ann"]["api_tokens"] == 1 and members["boss"]["api_tokens"] == 0
    listed = client.get(f"/api/members/{ann.id}/tokens").json()
    assert listed == [{k: v for k, v in created.items() if k != "token"}]
    assert client.get("/api/members/9999/tokens").status_code == 404
    # The token's own member ID must match.
    boss_id = members["boss"]["id"]
    assert client.delete(f"/api/members/{boss_id}/tokens/{created['id']}").status_code == 404
    assert client.delete(f"/api/members/{ann.id}/tokens/{created['id']}").status_code == 204
    assert anon.get("/api/v1/me", headers=bearer(created["token"])).status_code == 401


def test_deactivating_a_member_revokes_their_tokens(client, anon, db):
    ann = make_user(db, "ann")
    make_user(db, "boss", role="manager")
    login(client, "ann")
    token = new_token(client)["token"]
    switch(client, "boss")
    r = client.patch(f"/api/members/{ann.id}", json={"is_active": False})
    assert r.status_code == 200, r.text
    assert r.json()["api_tokens"] == 0
    assert anon.get("/api/v1/me", headers=bearer(token)).status_code == 401
    # Reactivating doesn't bring them back.
    client.patch(f"/api/members/{ann.id}", json={"is_active": True})
    assert anon.get("/api/v1/me", headers=bearer(token)).status_code == 401


def test_a_deactivated_members_token_is_refused_even_if_still_stored(anon, db, client):
    ann = make_user(db, "ann")
    login(client, "ann")
    token = new_token(client)["token"]
    db.refresh(ann)
    ann.is_active = False
    db.commit()
    r = anon.get("/api/v1/me", headers=bearer(token))
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "invalid_token"


# ---------------------------------------------------------------- one auth per surface


def test_the_read_api_refuses_the_cookie(client, db):
    make_user(db, "ann")
    login(client, "ann")
    r = client.get("/api/v1/me")
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "token_required"
    assert r.headers["WWW-Authenticate"] == "Bearer"


def test_tokens_are_refused_outside_the_read_api(client, anon, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    token = new_token(client)["token"]
    assert anon.get("/api/session", headers=bearer(token)).json()["user"] is None
    assert anon.get("/api/me/claims", headers=bearer(token)).status_code == 401
    assert anon.get("/api/titles/tv/100/history", headers=bearer(token)).status_code == 401
    r = anon.post("/api/claims", json=SEASON, headers={**bearer(token), "X-CSRF-Token": "x"})
    assert r.status_code == 401
    # Nor as a release source's token.
    assert anon.get("/api/ingest/v1/source", headers=bearer(token)).status_code == 401
    assert db.scalar(select(Claim)) is None


@pytest.mark.parametrize(
    "header",
    ["", "Bearer", "Bearer ", "Basic dXNlcjpwYXNz", "pt_abc"],
)
def test_missing_or_malformed_authorization(anon, header):
    r = anon.get("/api/v1/me", headers={"Authorization": header} if header else {})
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "token_required"


def test_wrong_tokens_count_toward_the_failure_limit(client, anon, db):
    make_user(db, "ann")
    login(client, "ann")
    good = new_token(client)["token"]
    for _ in range(LOGIN_FAILURES):
        r = anon.get("/api/v1/me", headers=bearer("pt_" + "x" * 43))
        assert r.status_code == 401
        assert r.json()["detail"]["code"] == "invalid_token"
    r = anon.get("/api/v1/me", headers=bearer(good))
    assert r.status_code == 429
    assert r.json()["detail"]["code"] == "rate_limited"
    assert int(r.headers["Retry-After"]) > 0
    # The same limit as logins: the address can't log in either.
    r = anon.post(
        "/api/auth/login",
        json={"username": "ann", "password": "whatever-password"},
        headers={"X-CSRF-Token": "x"},
    )
    assert r.status_code == 429
    with TestClient(client.app, client=("203.0.113.7", 50000)) as other:
        assert other.get("/api/v1/me", headers=bearer(good)).status_code == 200


# ---------------------------------------------------------------- endpoints


def test_me(client, anon, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    client.patch("/api/group", json={"name": "My Group"})
    token = new_token(client)["token"]
    r = anon.get("/api/v1/me", headers=bearer(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {
        "id",
        "username",
        "role",
        "account_role",
        "member_since",
        "group",
        "contribution",
        "labels",
    }
    assert body["contribution"] is None  # the module is off
    assert body["username"] == "boss" and body["role"] == "manager"
    assert body["account_role"] == "admin"
    assert body["group"] == {"name": "My Group"}
    assert r.headers["Cache-Control"] == "no-store"


def test_claims_are_the_token_owners_paginated_and_filtered(client, anon, db, catalog):
    make_user(db, "ann")
    make_user(db, "bob")
    login(client, "bob")
    assert client.post("/api/claims", json=MOVIE).status_code == 201
    switch(client, "ann")
    first = client.post("/api/claims", json=SEASON).json()
    other = {**SEASON, "season_number": 1}
    second = client.post("/api/claims", json=other).json()
    client.post(f"/api/claims/{first['id']}/cancel", json={})
    token = new_token(client)["token"]

    r = anon.get("/api/v1/claims", headers=bearer(token))
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["total"] == 2 and page["page"] == 1 and page["page_size"] == 50
    assert [c["id"] for c in page["items"]] == [second["id"], first["id"]]  # newest first
    item = page["items"][0]
    assert set(item) == {
        "id",
        "media_type",
        "tmdb_id",
        "season_number",
        "variant_key",
        "variant_label",
        "title",
        "state",
        "created_at",
        "renewed_at",
        "expires_at",
        "closed_at",
        "close_reason",
        "completion",
    }
    assert item["title"] == "The Show" and item["state"] == "active"

    r = anon.get("/api/v1/claims?state=canceled", headers=bearer(token)).json()
    assert r["total"] == 1 and r["items"][0]["id"] == first["id"]
    r = anon.get("/api/v1/claims?page=2&page_size=1", headers=bearer(token)).json()
    assert r["total"] == 2 and [c["id"] for c in r["items"]] == [first["id"]]
    assert anon.get("/api/v1/claims?page_size=101", headers=bearer(token)).status_code == 422
    assert anon.get("/api/v1/claims?state=bogus", headers=bearer(token)).status_code == 422


def test_title(client, anon, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    claimed = client.post("/api/claims", json=SEASON).json()
    db.add(
        Release(
            media_type="tv",
            tmdb_id=100,
            season_number=1,
            variant_key="res=1080p",
            title_snapshot="The Show",
            name="The.Show.S01.1080p-GRP",
            first_seen_at=datetime.now(UTC) - timedelta(days=1),
        )
    )
    db.commit()
    token = new_token(client)["token"]

    r = anon.get("/api/v1/titles/tv/100", headers=bearer(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "The Show" and body["imdb_id"] == "tt0000100" and body["in_catalog"]
    assert [s["season_number"] for s in body["seasons"]] == [1, 2]
    keys = [v["key"] for v in body["variants"]]
    assert "res=1080p" in keys
    assert len(body["works"]) == 2 * len(keys)
    works = {(w["season_number"], w["variant_key"]): w for w in body["works"]}
    assert works[(1, "res=1080p")]["state"] == "released"
    assert works[(1, "res=1080p")]["released"] is True
    s2 = works[(2, "res=1080p")]
    assert s2["state"] == "claimed" and s2["claim"]["member"] == "ann"
    assert s2["claim"]["id"] == claimed["id"]
    assert [rel["name"] for rel in body["releases"]] == ["The.Show.S01.1080p-GRP"]
    other = [w for k, w in works.items() if k[1] != "res=1080p"]
    assert all(w["state"] == "open" and w["claim"] is None for w in other)

    movie = anon.get("/api/v1/titles/movie/100", headers=bearer(token)).json()
    assert movie["seasons"] == [] and {w["season_number"] for w in movie["works"]} == {None}

    r = anon.get("/api/v1/titles/movie/424242", headers=bearer(token))
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert anon.get("/api/v1/titles/book/1", headers=bearer(token)).status_code == 422


def test_every_endpoint_needs_a_token(anon):
    for path in ("/api/v1/me", "/api/v1/claims", "/api/v1/titles/tv/100"):
        r = anon.get(path)
        assert r.status_code == 401, path
        assert r.json()["detail"]["code"] == "token_required"


def test_a_read_token_is_read_only(client, anon, db):
    make_user(db, "ann")
    login(client, "ann")
    token = new_token(client)["token"]
    assert anon.post("/api/v1/me", headers=bearer(token)).status_code == 405
    # Writes exist from read API 1.1 and need a write-scope token (test_api_v1_write.py).
    r = anon.post("/api/v1/claims", headers=bearer(token), json=MOVIE)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "write_scope_required"
