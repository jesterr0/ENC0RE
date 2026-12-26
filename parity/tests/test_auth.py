"""Setup, login, logout, session (from backend/tests/test_auth.py and test_security.py)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from conftest import ANON, PASSWORD, SETUP_TOKEN, Browser, eventually, login, make_user

LOGIN_FAILURES = 10


def setup_body(username="admin", password=PASSWORD, group="Test Group"):
    return {
        "setup_token": SETUP_TOKEN,
        "group_name": group,
        "username": username,
        "password": password,
    }


def attempt(client, password, username="alice"):
    return client.post(
        "/api/auth/login", json={"username": username, "password": password}, headers=ANON
    )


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


def test_setup_requires_operator_token(client):
    body = setup_body()
    del body["setup_token"]
    assert client.post("/api/setup", json=body, headers=ANON).status_code == 403
    body["setup_token"] = "incorrect"
    assert client.post("/api/setup", json=body, headers=ANON).status_code == 403
    assert client.get("/api/session").json()["needs_setup"] is True


def test_first_run_setup_creates_logged_in_admin(client):
    r = client.post("/api/setup", json=setup_body(), headers=ANON)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["user"] == {"id": body["user"]["id"], "username": "admin", "role": "admin", "avatar_url": None}
    assert body["group_name"] == "Test Group"
    assert body["appearance"] == {
        "theme_id": None,
        "color_scheme": None,
        "css_url": None,
        "seasonal_effects": True,
        "time_zone": None,
        "date_format": None,
    }

    me = client.get("/api/session").json()
    assert me["user"]["username"] == "admin"
    assert me["needs_setup"] is False
    assert me["csrf_token"] == body["csrf_token"]


def test_setup_records_activity_and_group_name(client, db):
    assert client.post("/api/setup", json=setup_body(group="  Spaced  "), headers=ANON).status_code == 201
    row = db.execute(
        "SELECT actor_id, actor_name, action, target_type, target_id, target_label, details"
        " FROM activity_entry"
    ).fetchall()
    assert row == [(None, "Server operator", "member.admin_created", "member", row[0][4], "admin", {})]
    assert client.get("/api/session").json()["group_name"] == "Spaced"


def test_setup_is_disabled_once_a_user_exists(client):
    assert client.post("/api/setup", json=setup_body(), headers=ANON).status_code == 201
    client.cookies.clear()  # a second, anonymous visitor
    r = client.post("/api/setup", json=setup_body("second"), headers=ANON)
    assert r.status_code == 409
    assert r.json() == {"detail": "Setup has already been completed."}


def test_concurrent_setup_creates_exactly_one_admin(base_url):
    def one(i: int) -> int:
        with Browser(base_url) as c:
            return c.post("/api/setup", json=setup_body(f"admin{i}"), headers=ANON).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(one, range(6)))
    assert sorted(codes) == [201, 409, 409, 409, 409, 409]


def test_setup_rejects_short_password_and_bad_input(client):
    r = client.post("/api/setup", json=setup_body(password="short"), headers=ANON)
    assert r.status_code == 422
    assert r.json() == {"detail": "Password must be at least 10 characters."}
    r = client.post("/api/setup", json=setup_body(username="a b"), headers=ANON)
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "username"]
    r = client.post("/api/setup", json={"username": "admin"}, headers=ANON)
    assert r.status_code == 422
    assert all(isinstance(d["msg"], str) for d in r.json()["detail"])
    assert client.get("/api/session").json()["needs_setup"] is True


def test_unsafe_request_without_csrf_header_is_rejected(client):
    r = client.post("/api/setup", json=setup_body())
    assert r.status_code == 403
    assert r.json() == {"detail": "Missing CSRF token."}


def test_login_and_logout(client, db):
    make_user(db, "Alice")
    bad = attempt(client, "wrong password")
    assert bad.status_code == 401
    assert bad.json() == {"detail": "Invalid username or password."}

    body = login(client, "ALICE")  # usernames are case-insensitive
    assert body["user"]["username"] == "Alice"
    assert body["two_factor_enabled"] is False

    r = client.post("/api/auth/logout")
    assert r.status_code == 204
    assert client.get("/api/session").json()["user"] is None


def test_logout_needs_a_session(client):
    r = client.post("/api/auth/logout", headers=ANON)
    assert r.status_code == 401
    assert r.json() == {"detail": "Login required."}


def test_session_bound_csrf_token_is_enforced(client, db):
    make_user(db, "bob")
    login(client, "bob")
    r = client.post("/api/auth/logout", headers={"X-CSRF-Token": "forged"})
    assert r.status_code == 403
    assert r.json() == {"detail": "Invalid CSRF token."}
    assert client.get("/api/session").json()["user"]["username"] == "bob"


def test_inactive_user_cannot_log_in(client, db):
    make_user(db, "carol", active=False)
    assert attempt(client, PASSWORD, "carol").status_code == 401


def test_session_cookie_flags(client, db):
    make_user(db, "dave")
    r = attempt(client, PASSWORD, "dave")
    cookie = r.headers["set-cookie"].lower()
    assert cookie.startswith("enc0re_session=")
    assert "httponly" in cookie
    assert "samesite=lax" in cookie
    assert "path=/" in cookie
    assert "max-age=2592000" in cookie
    assert "secure" not in cookie  # ENC0RE_SECURE_COOKIES=false


def test_login_records_last_login_and_clears_reset_request(client, db):
    uid = make_user(db, "erin")
    db.execute("UPDATE app_user SET reset_requested_at = now() WHERE id = %s", (uid,))
    login(client, "erin")
    row = db.execute(
        "SELECT last_login_at IS NOT NULL, last_seen_at IS NOT NULL, reset_requested_at"
        " FROM app_user WHERE id = %s",
        (uid,),
    ).fetchone()
    assert row == (True, True, None)


def test_expired_session_is_dropped(client, db):
    make_user(db, "fay")
    login(client, "fay")
    db.execute("UPDATE user_session SET expires_at = now() - interval '1 second'")
    assert client.get("/api/session").json()["user"] is None
    # The Python core commits after sending the response: allow it a moment.
    assert eventually(lambda: db.execute("SELECT count(*) FROM user_session").fetchone()[0] == 0)


def test_session_renewal_preserves_the_idle_window(client, db):
    make_user(db, "gus")
    login(client, "gus")
    db.execute(
        "UPDATE user_session SET last_seen_at = now() - interval '1 day',"
        " expires_at = now() + interval '1 day'"
    )
    assert client.get("/api/session").json()["user"]["username"] == "gus"
    window = db.execute("SELECT expires_at - last_seen_at FROM user_session").fetchone()[0]
    assert window.days == 2


def test_deactivated_member_loses_their_session(client, db):
    uid = make_user(db, "hal")
    login(client, "hal")
    db.execute("UPDATE app_user SET is_active = false WHERE id = %s", (uid,))
    assert client.get("/api/session").json()["user"] is None


# ------------------------------------------------------------------ limits


def test_failed_logins_are_limited_per_address(client, db):
    make_user(db, "alice")
    for _ in range(LOGIN_FAILURES):
        assert attempt(client, "wrong-password").status_code == 401
    # Blocked now, even with the right password, before the password is checked.
    r = attempt(client, PASSWORD)
    assert r.status_code == 429, r.text
    assert int(r.headers["Retry-After"]) > 0
    assert r.json()["detail"] == "Too many failed logins. Try again in 15 minutes."
    # Another address is not affected.
    with client.browser(same_address=False) as other:
        assert attempt(other, PASSWORD).status_code == 200


def test_unknown_usernames_count_too(client):
    for _ in range(LOGIN_FAILURES):
        assert attempt(client, "whatever-pass", username="nobody").status_code == 401
    assert attempt(client, "whatever-pass", username="nobody").status_code == 429


def test_a_successful_login_clears_the_count(client, db):
    make_user(db, "alice")
    for _ in range(LOGIN_FAILURES - 1):
        attempt(client, "wrong-password")
    assert attempt(client, PASSWORD).status_code == 200
    client.cookies.clear()
    for _ in range(LOGIN_FAILURES - 1):
        assert attempt(client, "wrong-password").status_code == 401


def test_overlong_login_fields_are_invalid(client):
    r = attempt(client, "x" * 1025)
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"] == ["body", "password"]


# ------------------------------------------------------------------ headers


@pytest.mark.parametrize("path", ["/api/session", "/api/version", "/api/nope", "/api/health"])
def test_api_responses_get_security_headers_and_no_store(client, path):
    r = client.get(path)
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["content-security-policy"] == "frame-ancestors 'none'"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["permissions-policy"] == "camera=(), microphone=(), geolocation=()"
    assert r.headers["cache-control"] == "no-store"


def test_unknown_api_path_is_json_404(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.json() == {"detail": "Not Found"}


def test_version_signed_out_is_only_the_contracts(client, db):
    signed_out = client.get("/api/version").json()
    assert list(signed_out) == ["contracts"]
    make_user(db, "alice")
    login(client, "alice")
    assert client.get("/api/version").json()["contracts"] == signed_out["contracts"]


def test_version_lists_contracts_and_events(client, db):
    make_user(db, "alice")
    login(client, "alice")
    body = client.get("/api/version").json()
    assert body["name"] == "Enc0re"
    assert body["contracts"]["release_source"] == ["1.0"]
    # Contract 2.0 (consumers poll over HTTP) is the Rust core's.
    assert body["contracts"]["completion_consumer"] == ["2.0", "2.1"]
    assert body["events"]["claim.completed"] == [1]
    assert body["events"]["ops.review_summary"] == [1]
