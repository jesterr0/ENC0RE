"""Read API 1.1: checklists and claims through personal API tokens, with token scopes."""

import pytest
from fastapi.testclient import TestClient

from enc0re.models import ApiToken, CatalogSeason, CatalogTitle
from tests.conftest import login, make_user
from tests.test_api_tokens import MOVIE, SEASON, bearer, switch

V1 = "/api/v1"


@pytest.fixture
def anon(client) -> TestClient:
    with TestClient(client.app) as c:
        yield c


@pytest.fixture
def catalog(db):
    db.add_all(
        [
            CatalogTitle(media_type="movie", tmdb_id=100, title="The Movie"),
            CatalogTitle(media_type="tv", tmdb_id=100, title="The Show"),
            CatalogSeason(series_id=100, season_number=2, name="Season 2"),
        ]
    )
    db.commit()


def token(client, scope="write", name="tool") -> dict:
    r = client.post("/api/account/tokens", json={"name": name, "scope": scope})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def ann(client, db, anon):
    """Ann with a write token and a read token: (write headers, read headers)."""
    make_user(db, "ann")
    login(client, "ann")
    return bearer(token(client, "write")["token"]), bearer(token(client, "read")["token"])


# ---------------------------------------------------------------- scopes


def test_tokens_default_to_read_and_existing_ones_stay_read(client, db):
    make_user(db, "ann")
    login(client, "ann")
    r = client.post("/api/account/tokens", json={"name": "old"})
    assert r.json()["scope"] == "read"
    assert client.get("/api/account/tokens").json()[0]["scope"] == "read"
    assert (
        client.post("/api/account/tokens", json={"name": "x", "scope": "admin"}).status_code == 422
    )
    assert db.query(ApiToken).one().scope == "read"


def test_a_read_token_cannot_write_anything(client, anon, ann, catalog):
    _, read = ann
    for method, path, body in (
        ("post", "/lists", {"name": "x"}),
        ("post", "/claims", MOVIE),
        ("post", "/claims/1/cancel", {}),
        ("post", "/claims/1/renew", None),
        ("patch", "/lists/1", {"name": "y"}),
        ("post", "/lists/1/items", {"items": [{"title": "a"}]}),
        ("patch", "/lists/1/items/1", {"done": True}),
        ("delete", "/lists/1/items/1", None),
    ):
        r = getattr(anon, method)(
            V1 + path, headers=read, **({"json": body} if body is not None else {})
        )
        assert r.status_code == 403, (method, path, r.text)
        assert r.json()["detail"]["code"] == "write_scope_required"
    assert anon.get(f"{V1}/lists", headers=read).status_code == 200


def test_the_cookie_is_not_accepted_here(client, ann):
    assert client.get(f"{V1}/lists").json()["detail"]["code"] == "token_required"
    assert client.post(f"{V1}/lists", json={"name": "x"}).status_code == 401


# ---------------------------------------------------------------- checklists


def test_checklist_lifecycle(anon, ann):
    write, read = ann
    made = anon.post(f"{V1}/lists", headers=write, json={"name": "Upgrades"})
    assert made.status_code == 201, made.text
    lst = made.json()
    assert lst["visibility"] == "private" and lst["items"] == [] and lst["can_manage"]
    path = f"{V1}/lists/{lst['id']}"

    added = anon.post(
        f"{path}/items",
        headers=write,
        json={"items": [{"title": "Movie", "note": "n"}, {"title": "Show", "done": True}]},
    )
    assert added.status_code == 201
    first, second = added.json()
    assert (first["title"], first["done"], second["done"]) == ("Movie", False, True)

    item = anon.patch(f"{path}/items/{first['id']}", headers=write, json={"done": True})
    assert item.json() == {**first, "done": True}
    assert (
        anon.patch(f"{path}/items/{first['id']}", headers=write, json={"note": ""}).json()["note"]
        == ""
    )

    renamed = anon.patch(path, headers=write, json={"description": "d"})
    assert renamed.json()["name"] == "Upgrades" and renamed.json()["description"] == "d"

    # A read token reads it.
    detail = anon.get(path, headers=read).json()
    assert detail["item_count"] == 2 and detail["done_count"] == 2
    assert [i["title"] for i in detail["items"]] == ["Movie", "Show"]
    assert anon.get(f"{V1}/lists", headers=read).json()[0]["item_count"] == 2
    assert "- [x] Movie" in anon.get(f"{path}/export", headers=read).text

    assert anon.delete(f"{path}/items/{second['id']}", headers=write).status_code == 204
    assert anon.delete(f"{path}/items/{second['id']}", headers=write).status_code == 404
    assert anon.get(path, headers=read).json()["item_count"] == 1


def test_checklist_permissions_match_the_app(client, db, anon, ann):
    write, _ = ann
    path = (
        f"{V1}/lists/{anon.post(f'{V1}/lists', headers=write, json={'name': 'Mine'}).json()['id']}"
    )

    make_user(db, "bob")
    switch(client, "bob")
    bob = bearer(token(client)["token"])
    err = anon.get(path, headers=bob)
    assert err.status_code == 404 and err.json()["detail"]["code"] == "not_found"
    assert anon.get(f"{V1}/lists", headers=bob).json() == []
    assert (
        anon.post(f"{path}/items", headers=bob, json={"items": [{"title": "x"}]}).status_code == 404
    )

    # Shared view-only: reads, can't edit.
    switch(client, "ann")
    assert (
        client.put(path.replace(V1, "/api") + "/members", json={"username": "bob"}).status_code
        == 204
    )
    assert anon.get(path, headers=bob).json()["can_edit"] is False
    r = anon.post(f"{path}/items", headers=bob, json={"items": [{"title": "x"}]})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "forbidden"


def test_checklist_input_is_validated(anon, ann):
    write, _ = ann
    path = f"{V1}/lists/{anon.post(f'{V1}/lists', headers=write, json={'name': 'L'}).json()['id']}"
    assert anon.post(f"{V1}/lists", headers=write, json={"name": " "}).status_code == 422
    assert anon.post(f"{path}/items", headers=write, json={"items": []}).status_code == 422
    assert (
        anon.post(f"{path}/items", headers=write, json={"items": [{"title": ""}]}).status_code
        == 422
    )
    assert anon.get(f"{V1}/lists/0", headers=write).status_code == 422
    # One line each, as in the app.
    item = anon.post(f"{path}/items", headers=write, json={"items": [{"title": "a\nb"}]}).json()[0]
    assert item["title"] == "a b"


# ---------------------------------------------------------------- claims


def test_claim_check_create_renew_cancel(client, db, anon, ann, catalog):
    write, read = ann
    make_user(db, "boss", role="admin")
    switch(client, "boss")
    assert client.patch("/api/group", json={"lifetime_days": 10}).status_code == 200
    check = anon.get(f"{V1}/claims/check", headers=read, params=SEASON)
    assert check.status_code == 200, check.text
    assert check.json()["blocked"] is None and check.json()["title"] == "The Show"

    made = anon.post(f"{V1}/claims", headers=write, json=SEASON)
    assert made.status_code == 201, made.text
    c = made.json()
    assert c["state"] == "active" and c["season_number"] == 2 and "member" not in c
    assert anon.get(f"{V1}/claims", headers=read).json()["total"] == 1

    again = anon.post(f"{V1}/claims", headers=write, json=SEASON)
    assert again.status_code == 409 and "code" in again.json()["detail"]
    assert anon.get(f"{V1}/claims/check", headers=read, params=SEASON).json()["blocked"]

    assert anon.post(f"{V1}/claims/{c['id']}/renew", headers=write).status_code == 200
    out = anon.post(f"{V1}/claims/{c['id']}/cancel", headers=write, json={"reason": "no"})
    assert out.status_code == 200 and out.json()["state"] == "canceled"
    assert anon.post(f"{V1}/claims/{c['id']}/cancel", headers=write, json={}).status_code == 409


def test_a_token_only_touches_its_own_claims_even_for_managers(client, db, anon, ann, catalog):
    write, _ = ann
    mine = anon.post(f"{V1}/claims", headers=write, json=MOVIE).json()

    make_user(db, "boss", role="manager")
    switch(client, "boss")
    boss = bearer(token(client)["token"])
    for action in ("cancel", "renew"):
        r = anon.post(f"{V1}/claims/{mine['id']}/{action}", headers=boss, json={"reason": "x"})
        assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert client.get(f"/api/claims/{mine['id']}").json()["state"] == "active"
