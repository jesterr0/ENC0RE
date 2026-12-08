"""Member-owned contact information and password changes."""

from fastapi.testclient import TestClient

from tests.conftest import PASSWORD, login, make_user

EMAIL = "/api/account/email"
CHANGE_PASSWORD = "/api/account/password"


def test_member_can_manage_only_their_contact_email(client, db):
    member = make_user(db, "member")
    other = make_user(db, "other")
    other.email = "other@example.com"
    db.commit()

    assert client.get(EMAIL).status_code == 401
    session = login(client, member.username)
    assert "email" not in session["user"]
    assert client.get(EMAIL).json() == {"email": None}

    address = "member@example.com"
    body = {"email": address, "current_password": PASSWORD}
    assert client.put(EMAIL, json=body, headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.put(EMAIL, json={**body, "current_password": "wrong"}).status_code == 403
    assert client.put(EMAIL, json={**body, "email": "invalid"}).status_code == 422
    assert client.get(EMAIL).json() == {"email": None}
    assert client.put(EMAIL, json={**body, "user_id": other.id}).json() == {"email": address}
    assert client.get(EMAIL).json() == {"email": address}
    assert client.put(EMAIL, json={**body, "email": None}).json() == {"email": None}
    db.refresh(other)
    assert other.email == "other@example.com"


def test_password_change_revokes_other_sessions_and_reset_links(client, db):
    member = make_user(db, "member")
    owner = make_user(db, "owner", role="admin")
    with TestClient(client.app) as staff, TestClient(client.app) as other_browser:
        login(staff, owner.username)
        link = staff.post(f"/api/members/{member.id}/password-reset", json={})
        assert link.status_code == 201, link.text
        token = link.json()["path"].rsplit("/", 1)[1]
        login(other_browser, member.username)
        login(client, member.username)

        new_password = "a different long password"
        body = {"current_password": PASSWORD, "new_password": new_password}
        assert (
            client.put(CHANGE_PASSWORD, json={**body, "new_password": "short"}).status_code == 422
        )
        assert (
            client.put(CHANGE_PASSWORD, json={**body, "current_password": "wrong"}).status_code
            == 403
        )
        assert other_browser.get(EMAIL).status_code == 200
        assert client.put(CHANGE_PASSWORD, json=body).status_code == 204
        assert client.get(EMAIL).status_code == 200
        assert other_browser.get(EMAIL).status_code == 401
        assert staff.get(f"/api/links/{token}").status_code == 410

        other_browser.cookies.clear()
        old_login = {"username": member.username, "password": PASSWORD}
        assert other_browser.post("/api/auth/login", json=old_login).status_code == 401
        login(other_browser, member.username, new_password)
