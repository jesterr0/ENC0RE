"""Checklist permission boundaries across the index, mutations, and export."""

from fastapi.testclient import TestClient
from sqlalchemy import select

from enc0re.models import User
from tests.conftest import login, make_user


def test_private_checklist_permissions_and_revocation(client, db):
    make_user(db, "owner")
    guest = make_user(db, "guest")
    guest_id = guest.id
    login(client, "owner")
    path = f"/api/lists/{client.post('/api/lists', json={'name': 'Upgrades'}).json()['id']}"
    assert (
        client.post(f"{path}/items", json={"text": "- [x] Movie - note\nSeries"}).status_code == 204
    )

    with TestClient(client.app) as guest_client:
        login(guest_client, "guest")
        assert guest_client.get("/api/lists").json() == []
        assert guest_client.get(path).status_code == 404
        assert guest_client.get(f"{path}/export").status_code == 404

        assert client.put(f"{path}/members", json={"username": "Guest"}).status_code == 204
        assert [row["name"] for row in guest_client.get("/api/lists").json()] == ["Upgrades"]
        detail = guest_client.get(path)
        assert detail.headers["Cache-Control"] == "no-store"
        data = detail.json()
        assert not data["can_edit"]
        assert data["members"] == []
        item_path = f"{path}/items/{data['items'][0]['id']}"
        assert guest_client.patch(item_path, json={"done": False}).status_code == 403
        export = guest_client.get(f"{path}/export")
        assert export.status_code == 200
        assert "- [x] Movie - note" in export.text

        assert (
            client.put(f"{path}/members", json={"username": "guest", "can_edit": True}).status_code
            == 204
        )
        assert guest_client.patch(item_path, json={"done": False}).status_code == 204
        assert guest_client.get(path).json()["items"][0]["note"] == "note"
        assert guest_client.delete(path).status_code == 403
        assert client.delete(f"{path}/members/{guest_id}").status_code == 204
        assert guest_client.get(path).status_code == 404
        assert guest_client.get("/api/lists").json() == []


def test_group_visibility_and_staff_oversight(client, db):
    make_user(db, "member")
    make_user(db, "admin", role="admin")
    make_user(db, "manager", role="manager")
    login(client, "member")
    member_list = client.post("/api/lists", json={"name": "Member list"}).json()["id"]

    with TestClient(client.app) as admin, TestClient(client.app) as manager:
        login(admin, "admin")
        login(manager, "manager")
        assert admin.get(f"/api/lists/{member_list}").json()["can_manage"]
        staff_list = admin.post("/api/lists", json={"name": "Staff list"}).json()["id"]
        path = f"/api/lists/{staff_list}"
        assert manager.get(path).status_code == 404
        assert admin.put(f"{path}/visibility", json={"visibility": "group"}).status_code == 204
        assert client.get(path).json()["can_edit"]
        item = client.post(f"{path}/items", json={"text": "One"})
        assert item.status_code == 204
        item_id = client.get(path).json()["items"][0]["id"]
        assert (
            client.patch(
                f"/api/lists/{member_list}/items/{item_id}", json={"done": True}
            ).status_code
            == 404
        )
        assert manager.get(path).json()["can_manage"]
        assert admin.put(f"{path}/visibility", json={"visibility": "private"}).status_code == 204
        assert client.get(path).status_code == 404
        assert manager.get(path).status_code == 404


def test_index_counts_items_and_done(client, db):
    make_user(db, "owner")
    login(client, "owner")
    path = f"/api/lists/{client.post('/api/lists', json={'name': 'Upgrades'}).json()['id']}"
    client.post(f"{path}/items", json={"text": "- [x] One\n- [ ] Two\n- [x] Three"})
    (card,) = client.get("/api/lists").json()
    assert (card["item_count"], card["done_count"]) == (3, 2)


def test_unchanged_lists_answer_not_modified(client, db):
    make_user(db, "owner")
    make_user(db, "guest")
    login(client, "owner")
    path = f"/api/lists/{client.post('/api/lists', json={'name': 'Upgrades'}).json()['id']}"
    client.post(f"{path}/items", json={"text": "One"})

    for url in (path, "/api/lists"):
        first = client.get(url)
        etag = first.headers["ETag"]
        again = client.get(url, headers={"If-None-Match": etag})
        assert again.status_code == 304 and again.headers["ETag"] == etag and not again.content

    detail_tag = client.get(path).headers["ETag"]
    index_tag = client.get("/api/lists").headers["ETag"]
    item = client.get(path).json()["items"][0]["id"]
    assert client.patch(f"{path}/items/{item}", json={"done": True}).status_code == 204
    assert client.get(path, headers={"If-None-Match": detail_tag}).status_code == 200
    changed = client.get("/api/lists", headers={"If-None-Match": index_tag})
    assert changed.status_code == 200 and changed.json()[0]["done_count"] == 1

    # Another member's tag never matches: what they may do can differ.
    assert client.put(f"{path}/members", json={"username": "guest"}).status_code == 204
    owner_tag = client.get(path).headers["ETag"]
    with TestClient(client.app) as guest_client:
        login(guest_client, "guest")
        assert guest_client.get(path, headers={"If-None-Match": owner_tag}).status_code == 200
        # Losing access still answers 404, whatever tag is sent.
        guest_tag = guest_client.get(path).headers["ETag"]
        assert client.delete(f"{path}/members/{db_user_id(db, 'guest')}").status_code == 204
        assert guest_client.get(path, headers={"If-None-Match": guest_tag}).status_code == 404


def db_user_id(db, username):
    return db.scalar(select(User.id).where(User.username == username))
