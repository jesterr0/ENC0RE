"""Checklist permission boundaries across the index, mutations, and export."""

from fastapi.testclient import TestClient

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
