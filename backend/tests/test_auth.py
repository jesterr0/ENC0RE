from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from enc0re.auth.sessions import create_session, find_session
from tests.conftest import PASSWORD, login, make_user

ANON = {"X-CSRF-Token": "anonymous"}


@pytest.fixture(autouse=True)
def configure_browser_setup(monkeypatch):
    from enc0re.config import get_config

    monkeypatch.setattr(get_config(), "setup_token", "test-operator-token")


def test_setup_requires_operator_token(client, monkeypatch):
    from enc0re.config import get_config

    body = setup_body()
    del body["setup_token"]
    assert client.post("/api/setup", json=body, headers=ANON).status_code == 403
    body["setup_token"] = "incorrect"
    assert client.post("/api/setup", json=body, headers=ANON).status_code == 403
    monkeypatch.setattr(get_config(), "setup_token", "")
    assert client.post("/api/setup", json=setup_body(), headers=ANON).status_code == 403
    assert client.get("/api/session").json()["needs_setup"] is True


def setup_body(username="admin", password=PASSWORD, group="Test Group"):
    return {
        "setup_token": "test-operator-token",
        "group_name": group,
        "username": username,
        "password": password,
    }


def test_fresh_install_needs_setup(client):
    r = client.get("/api/session")
    assert r.status_code == 200
    assert r.json() == {
        "user": None,
        "appearance": None,
        "csrf_token": None,
        "needs_setup": True,
        "group_name": "",
        "contribution_enabled": False,
        "tools_enabled": False,
        "tools_acknowledgments": False,
        "tools_outdated": 0,
        "tools_important_outdated": 0,
        "forum_enabled": False,
        "forum_moderator": False,
        "forum_unread": 0,
        "two_factor_enabled": False,
        "two_factor_setup_required": False,
        "requests_enabled": False,
        "requests_open": 0,
        "requests_strip": False,
        "nav_hidden": [],
        "reset_requests": 0,
    }


def test_first_run_setup_creates_logged_in_admin(client):
    r = client.post("/api/setup", json=setup_body(), headers=ANON)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"]["role"] == "admin"
    assert body["group_name"] == "Test Group"

    me = client.get("/api/session").json()
    assert me["user"]["username"] == "admin"
    assert me["needs_setup"] is False
    assert me["csrf_token"] == body["csrf_token"]


def test_setup_is_disabled_once_a_user_exists(client):
    assert client.post("/api/setup", json=setup_body(), headers=ANON).status_code == 201
    client.cookies.clear()  # a second, anonymous visitor
    r = client.post("/api/setup", json=setup_body("second"), headers=ANON)
    assert r.status_code == 409


def test_concurrent_setup_creates_exactly_one_manager(client):
    from enc0re.web.app import create_app

    def attempt(i: int) -> int:
        with TestClient(create_app()) as c:
            return c.post("/api/setup", json=setup_body(f"admin{i}"), headers=ANON).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))
    assert sorted(codes) == [201, 409, 409, 409, 409, 409]


def test_setup_rejects_short_password(client):
    r = client.post("/api/setup", json=setup_body(password="short"), headers=ANON)
    assert r.status_code == 422
    assert client.get("/api/session").json()["needs_setup"] is True


def test_unsafe_request_without_csrf_header_is_rejected(client):
    r = client.post("/api/setup", json=setup_body())
    assert r.status_code == 403


def test_login_and_logout(client, db):
    make_user(db, "Alice")
    bad = client.post(
        "/api/auth/login", json={"username": "alice", "password": "wrong password"}, headers=ANON
    )
    assert bad.status_code == 401

    body = login(client, "ALICE")  # usernames are case-insensitive
    assert body["user"]["username"] == "Alice"

    r = client.post("/api/auth/logout")
    assert r.status_code == 204
    assert client.get("/api/session").json()["user"] is None


def test_session_bound_csrf_token_is_enforced(client, db):
    make_user(db, "bob")
    login(client, "bob")
    r = client.post("/api/auth/logout", headers={"X-CSRF-Token": "forged"})
    assert r.status_code == 403
    assert client.get("/api/session").json()["user"]["username"] == "bob"


def test_inactive_user_cannot_log_in(client, db):
    user = make_user(db, "carol")
    user.is_active = False
    db.commit()
    r = client.post(
        "/api/auth/login", json={"username": "carol", "password": PASSWORD}, headers=ANON
    )
    assert r.status_code == 401


def test_session_cookie_flags(client, db):
    make_user(db, "dave")
    r = client.post(
        "/api/auth/login", json={"username": "dave", "password": PASSWORD}, headers=ANON
    )
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=lax" in cookie


def test_session_renewal_preserves_the_idle_window(db):
    user = make_user(db, "member")
    token, session = create_session(db, user, 2)
    session.created_at = datetime.now(UTC) - timedelta(days=3)
    session.last_seen_at = datetime.now(UTC) - timedelta(days=1)
    session.expires_at = session.last_seen_at + timedelta(days=2)
    db.commit()

    assert find_session(db, token) is session
    assert session.expires_at - session.last_seen_at == timedelta(days=2)
