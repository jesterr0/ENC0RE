"""Two-factor login, account email and password, reset requests and links
(from backend/tests/test_two_factor.py, test_account_credentials.py and
test_reset_requests.py: the parts that need only the auth routes)."""

import base64
import hashlib
import hmac
import struct
import time

from conftest import ANON, PASSWORD, eventually, login, make_user

EMAIL = "/api/account/email"
CHANGE_PASSWORD = "/api/account/password"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
RECOVERY = ["abcde-fghjk", "mnpqr-stuvw"]


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**6).zfill(6)


def now_code() -> str:
    return code_at(SECRET, int(time.time() // 30))


def enable_two_factor(db, user_id: int) -> None:
    db.execute(
        "UPDATE app_user SET totp_secret = %s, totp_enabled_at = now(), totp_last_step = NULL"
        " WHERE id = %s",
        (SECRET, user_id),
    )
    for code in RECOVERY:
        raw = code.replace("-", "")
        db.execute(
            "INSERT INTO recovery_code (user_id, code_hash) VALUES (%s, %s)",
            (user_id, hashlib.sha256(raw.encode()).hexdigest()),
        )


def password_step(client, username: str) -> str:
    client.cookies.clear()
    r = client.post(
        "/api/auth/login", json={"username": username, "password": PASSWORD}, headers=ANON
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"two_factor": True, "challenge": body["challenge"]}
    assert "enc0re_session" not in client.cookies
    return body["challenge"]


def code_step(client, challenge: str, code: str):
    return client.post(
        "/api/auth/login/two-factor", json={"challenge": challenge, "code": code}, headers=ANON
    )


def issue_reset_link(db, user_id: int) -> str:
    """A reset link as staff would issue it (the members route isn't ported yet)."""
    token = f"reset-token-{user_id}-{time.monotonic_ns()}"
    db.execute(
        "INSERT INTO access_link (kind, token_hash, user_id, expires_at)"
        " VALUES ('password_reset', %s, %s, now() + interval '1 hour')",
        (hashlib.sha256(token.encode()).hexdigest(), user_id),
    )
    return token


def issue_invite(db, role: str = "member") -> str:
    token = f"invite-token-{time.monotonic_ns()}"
    db.execute(
        "INSERT INTO access_link (kind, token_hash, role, expires_at)"
        " VALUES ('invite', %s, %s, now() + interval '1 hour')",
        (hashlib.sha256(token.encode()).hexdigest(), role),
    )
    return token


# ---------------------------------------------------------------- two-factor login


def test_login_with_a_code(client, db):
    enable_two_factor(db, make_user(db, "ann"))
    challenge = password_step(client, "ann")
    r = code_step(client, challenge, now_code())
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "ann"
    assert r.json()["two_factor_enabled"] is True
    assert client.get("/api/session").json()["user"]["username"] == "ann"
    # The challenge is used up, and so is the code's step.
    client.cookies.clear()
    assert code_step(client, challenge, now_code()).status_code == 410
    assert code_step(client, password_step(client, "ann"), now_code()).status_code == 401


def test_wrong_codes_count_and_end_the_challenge(client, db):
    enable_two_factor(db, make_user(db, "ann"))
    challenge = password_step(client, "ann")
    for _ in range(5):
        r = code_step(client, challenge, "000000")
        assert r.status_code == 401
        assert r.json() == {"detail": "That code isn't right."}
    # Spent after five tries, even with the right code.
    r = code_step(client, challenge, now_code())
    assert r.status_code == 410
    assert r.json() == {"detail": "This sign-in has expired. Enter your password again."}
    # Wrong codes count on the failed-login limit (10 per address).
    for _ in range(5):
        assert code_step(client, password_step(client, "ann"), "000000").status_code == 401
    r = client.post("/api/auth/login", json={"username": "ann", "password": PASSWORD}, headers=ANON)
    assert r.status_code == 429


def test_expired_and_deactivated_challenges(client, db):
    uid = make_user(db, "ann")
    enable_two_factor(db, uid)
    challenge = password_step(client, "ann")
    db.execute("UPDATE login_challenge SET expires_at = now()")
    assert code_step(client, challenge, now_code()).status_code == 410

    challenge = password_step(client, "ann")
    db.execute("UPDATE app_user SET is_active = false WHERE id = %s", (uid,))
    assert code_step(client, challenge, now_code()).status_code == 410


def test_recovery_code_works_once(client, db):
    enable_two_factor(db, make_user(db, "ann"))
    r = code_step(client, password_step(client, "ann"), RECOVERY[0].upper())
    assert r.status_code == 200, r.text
    assert code_step(client, password_step(client, "ann"), RECOVERY[0]).status_code == 401
    # Without the dash works too.
    r = code_step(client, password_step(client, "ann"), RECOVERY[1].replace("-", ""))
    assert r.status_code == 200
    left = db.execute("SELECT count(*) FROM recovery_code WHERE used_at IS NULL").fetchone()[0]
    assert left == 0


def test_requirement_gates_everything_but_setup_and_logout(client, db):
    make_user(db, "boss", role="manager")
    db.execute(
        "INSERT INTO instance_setting (key, value) VALUES ('auth.require_two_factor', '\"managers\"')"
    )
    body = login(client, "boss")
    assert body["two_factor_setup_required"] is True
    r = client.get(EMAIL)
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "two_factor_setup_required"
    assert client.post("/api/auth/logout").status_code == 204


# ---------------------------------------------------------------- account


def test_member_can_manage_only_their_contact_email(client, db):
    make_user(db, "member")
    other = make_user(db, "other")
    db.execute("UPDATE app_user SET email = 'other@example.com' WHERE id = %s", (other,))

    assert client.get(EMAIL).status_code == 401
    session = login(client, "member")
    assert "email" not in session["user"]
    assert client.get(EMAIL).json() == {"email": None}

    address = "member@example.com"
    body = {"email": address, "current_password": PASSWORD}
    assert client.put(EMAIL, json=body, headers={"X-CSRF-Token": ""}).status_code == 403
    r = client.put(EMAIL, json={**body, "current_password": "wrong"})
    assert r.status_code == 403
    assert r.json() == {"detail": "That password isn't right."}
    assert client.put(EMAIL, json={**body, "email": "invalid"}).status_code == 422
    assert client.get(EMAIL).json() == {"email": None}
    assert client.put(EMAIL, json={**body, "user_id": other}).json() == {"email": address}
    assert client.get(EMAIL).json() == {"email": address}
    assert client.put(EMAIL, json={**body, "email": None}).json() == {"email": None}
    assert db.execute("SELECT email FROM app_user WHERE id = %s", (other,)).fetchone()[0] == (
        "other@example.com"
    )
    # The Python core commits after sending the response: allow it a moment.
    assert eventually(lambda: [r[0] for r in db.execute("SELECT action FROM activity_entry")]
                      == ["member.email_changed", "member.email_changed"])


def test_password_change_revokes_other_sessions_and_reset_links(client, db):
    uid = make_user(db, "member")
    token = issue_reset_link(db, uid)
    with client.browser() as other_browser:
        login(other_browser, "member")
        login(client, "member")

        new_password = "a different long password"
        body = {"current_password": PASSWORD, "new_password": new_password}
        r = client.put(CHANGE_PASSWORD, json={**body, "new_password": "short"})
        assert r.status_code == 422
        assert r.json() == {"detail": "Password must be at least 10 characters."}
        assert client.put(CHANGE_PASSWORD, json={**body, "current_password": "wrong"}).status_code == 403
        assert other_browser.get(EMAIL).status_code == 200
        assert client.put(CHANGE_PASSWORD, json=body).status_code == 204
        assert client.get(EMAIL).status_code == 200
        assert other_browser.get(EMAIL).status_code == 401
        assert client.get(f"/api/links/{token}").status_code == 410

        other_browser.cookies.clear()
        old_login = {"username": "member", "password": PASSWORD}
        assert other_browser.post("/api/auth/login", json=old_login, headers=ANON).status_code == 401
        login(other_browser, "member", new_password)


# ---------------------------------------------------------------- reset requests


def ask(client, username):
    with client.browser() as anonymous:
        return anonymous.post("/api/auth/reset-request", json={"username": username}, headers=ANON)


def test_reset_request_same_answer_whether_or_not_the_account_exists(client, db):
    make_user(db, "sam")
    known, unknown = ask(client, "SAM"), ask(client, "nobody")
    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content == b"null"


def test_admins_see_reset_requests_and_a_repeat_keeps_the_first_time(client, db):
    sam = make_user(db, "sam")
    make_user(db, "root", role="admin")
    make_user(db, "boss", role="manager")
    assert ask(client, "sam").status_code == 202
    first = db.execute("SELECT reset_requested_at FROM app_user WHERE id = %s", (sam,)).fetchone()[0]
    assert first is not None
    assert ask(client, "sam").status_code == 202
    again = db.execute("SELECT reset_requested_at FROM app_user WHERE id = %s", (sam,)).fetchone()[0]
    assert again == first
    login(client, "root")
    assert client.get("/api/session").json()["reset_requests"] == 1
    with client.browser() as manager:
        assert login(manager, "boss")["reset_requests"] == 0


def test_deactivated_accounts_are_ignored(client, db):
    sam = make_user(db, "sam", active=False)
    assert ask(client, "sam").status_code == 202
    assert db.execute("SELECT reset_requested_at FROM app_user WHERE id = %s", (sam,)).fetchone()[0] is None


def test_reset_requests_are_limited_per_address(client):
    for _ in range(5):
        assert ask(client, "anyone").status_code == 202
    r = ask(client, "anyone")
    assert r.status_code == 429
    assert "Retry-After" in r.headers
    assert r.json() == {"detail": "Too many reset requests. Try again later."}


# ---------------------------------------------------------------- links


def test_reset_link_info_and_use(client, db):
    uid = make_user(db, "ann")
    db.execute("INSERT INTO instance_setting (key, value) VALUES ('group.name', '\"Grp\"')")
    token = issue_reset_link(db, uid)
    info = client.get(f"/api/links/{token}")
    assert info.json() == {"kind": "password_reset", "role": None, "username": "ann", "group_name": "Grp"}
    r = client.post(f"/api/password-reset/{token}", json={"password": "short"}, headers=ANON)
    assert r.status_code == 422
    r = client.post(f"/api/password-reset/{token}", json={"password": "a brand new password"}, headers=ANON)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "ann"
    assert client.get(f"/api/links/{token}").status_code == 410
    client.cookies.clear()
    r = client.post(f"/api/password-reset/{token}", json={"password": "a brand new password"}, headers=ANON)
    assert r.status_code == 410
    client.cookies.clear()
    login(client, "ann", "a brand new password")


def test_reset_link_asks_for_the_code(client, db):
    uid = make_user(db, "ann")
    enable_two_factor(db, uid)
    previous_challenge = password_step(client, "ann")
    token = issue_reset_link(db, uid)
    r = client.post(f"/api/password-reset/{token}", json={"password": "a brand new password"}, headers=ANON)
    assert r.status_code == 200, r.text
    assert r.json()["two_factor"] is True
    assert client.get("/api/session").json()["user"] is None
    assert code_step(client, previous_challenge, now_code()).status_code == 410
    r = code_step(client, r.json()["challenge"], now_code())
    assert r.status_code == 200, r.text


def test_invite_accept(client, db):
    token = issue_invite(db, "manager")
    make_user(db, "taken")
    assert client.get(f"/api/links/{token}").json()["role"] == "manager"
    body = {"username": "Taken", "password": "a long enough password"}
    r = client.post(f"/api/invites/accept/{token}", json=body, headers=ANON)
    assert r.status_code == 409
    assert r.json() == {"detail": "That username is taken."}
    # The failed attempt left the invite usable.
    body["username"] = "newbie"
    r = client.post(f"/api/invites/accept/{token}", json=body, headers=ANON)
    assert r.status_code == 201, r.text
    assert r.json()["user"]["role"] == "manager"
    client.cookies.clear()
    assert client.post(f"/api/invites/accept/{token}", json=body, headers=ANON).status_code == 410
    used_by = db.execute("SELECT used_by_id FROM access_link").fetchone()[0]
    assert used_by == r.json()["user"]["id"]
