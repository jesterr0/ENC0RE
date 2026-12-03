"""Failed-login limit and security headers (web/security.py)."""

import pytest
from fastapi.testclient import TestClient

from enc0re.web.app import create_app
from enc0re.web.security import LOGIN_FAILURES, FailureLimiter
from tests.conftest import PASSWORD, make_user

ANON = {"X-CSRF-Token": "anonymous"}


def attempt(client: TestClient, password: str, username: str = "alice"):
    return client.post(
        "/api/auth/login", json={"username": username, "password": password}, headers=ANON
    )


# ------------------------------------------------------------------ the limiter


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_blocks_after_the_limit_until_the_window_passes():
    clock = Clock()
    limiter = FailureLimiter(3, 60, clock=clock)
    for _ in range(2):
        limiter.fail("a")
    assert limiter.retry_after("a") is None
    limiter.fail("a")
    assert limiter.retry_after("a") == 60
    assert limiter.retry_after("b") is None  # per key
    clock.now += 59.5
    assert limiter.retry_after("a") == 1
    clock.now += 0.5  # the first failure leaves the window
    assert limiter.retry_after("a") is None


def test_limiter_window_slides():
    clock = Clock()
    limiter = FailureLimiter(2, 60, clock=clock)
    limiter.fail("a")
    clock.now += 40
    limiter.fail("a")
    assert limiter.retry_after("a") == 20  # until the first one expires
    clock.now += 20
    assert limiter.retry_after("a") is None
    limiter.fail("a")
    assert limiter.retry_after("a") == 40


def test_limiter_clear_and_memory_bound():
    clock = Clock()
    limiter = FailureLimiter(1, 60, clock=clock, max_keys=3)
    limiter.fail("a")
    limiter.clear("a")
    assert limiter.retry_after("a") is None
    for key in "abc":
        limiter.fail(key)
    clock.now += 61  # all expired: swept when a new key arrives
    limiter.fail("d")
    assert len(limiter._failures) == 1
    for key in "efg":  # full of live entries: the oldest go
        limiter.fail(key)
    assert len(limiter._failures) <= 3
    assert limiter.retry_after("g") == 60


# ------------------------------------------------------------------ login


def test_failed_logins_are_limited_per_address(client, db):
    make_user(db, "alice")
    for _ in range(LOGIN_FAILURES):
        assert attempt(client, "wrong-password").status_code == 401
    # Blocked now, even with the right password, before the password is checked.
    r = attempt(client, PASSWORD)
    assert r.status_code == 429, r.text
    assert int(r.headers["Retry-After"]) > 0
    assert "Too many failed logins" in r.json()["detail"]
    # Another address (same app, so the same limiter) is not affected.
    with TestClient(client.app, client=("203.0.113.7", 50000)) as other:
        assert attempt(other, PASSWORD).status_code == 200


def test_unknown_usernames_count_too(client, db):
    for _ in range(LOGIN_FAILURES):
        assert attempt(client, "whatever-pass", username="nobody").status_code == 401
    assert attempt(client, "whatever-pass", username="nobody").status_code == 429


def test_a_successful_login_clears_the_count(client, db):
    make_user(db, "alice")
    for _ in range(LOGIN_FAILURES - 1):
        attempt(client, "wrong-password")
    assert attempt(client, PASSWORD).status_code == 200
    client.cookies.clear()  # log in again as a visitor without a session
    for _ in range(LOGIN_FAILURES - 1):
        assert attempt(client, "wrong-password").status_code == 401


def test_each_app_has_its_own_limiter():
    assert create_app().state.login_limiter is not create_app().state.login_limiter


# ------------------------------------------------------------------ headers


@pytest.mark.parametrize("path", ["/api/session", "/api/version", "/api/nope"])
def test_api_responses_get_security_headers_and_no_store(client, path):
    r = client.get(path)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert r.headers["referrer-policy"] == "same-origin"
    assert r.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    assert r.headers["cache-control"] == "no-store"


def test_headers_set_by_a_route_are_kept(client, tmp_path, monkeypatch):
    """Media files keep their own sandboxing policy and long cache."""
    name = "logo-0123456789abcdef.png"
    (tmp_path / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    monkeypatch.setattr("enc0re.web.app.media_path", lambda n: tmp_path / n if n == name else None)
    r = client.get(f"/media/{name}")
    assert r.status_code == 200, r.text
    assert r.headers["content-security-policy"].endswith("sandbox")
    assert r.headers["cache-control"].startswith("public, max-age=31536000")
    assert r.headers["x-frame-options"] == "DENY"
    # One header each, not the route's plus the middleware's.
    assert len(r.headers.get_list("content-security-policy")) == 1
    assert len(r.headers.get_list("x-content-type-options")) == 1


def test_frontend_pages_get_security_headers(client):
    r = client.get("/")
    assert r.headers["x-frame-options"] == "DENY"
    assert "no-store" not in r.headers.get("cache-control", "")
