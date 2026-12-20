"""Two-factor setup on the Account page, recovery codes, turning it off, the
admin reset, and personal API tokens (from backend/tests/test_two_factor.py
and test_api_tokens.py). Codes come from the real clock: the servers accept
one step either side of now, so `step + 1` is usable right away."""

import hashlib
import time

from conftest import ANON, PASSWORD, login, make_user
from test_account import code_at

TWO_FACTOR = "/api/account/two-factor"


def step() -> int:
    return int(time.time() // 30)


def enable(client) -> tuple[str, list[str], int]:
    """Turn two-factor on for the logged-in client: (key, recovery codes, step used)."""
    r = client.post(TWO_FACTOR, json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    used = step()
    r = client.post(f"{TWO_FACTOR}/confirm", json={"code": code_at(secret, used)})
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"], used


def sessions(db, user_id: int) -> int:
    return db.execute("SELECT count(*) FROM user_session WHERE user_id = %s", (user_id,)).fetchone()[0]


def test_enrolment(client, db):
    uid = make_user(db, "ann")
    db.execute("INSERT INTO instance_setting (key, value) VALUES ('group.name', '\"My Group\"')")
    login(client, "ann")
    other = client.browser()
    login(other, "ann")
    assert sessions(db, uid) == 2
    original_cookie = client.cookies["enc0re_session"]

    status = client.get(TWO_FACTOR).json()
    assert status == {
        "enabled": False,
        "enabled_at": None,
        "recovery_codes_left": 0,
        "recovery_codes_low": 3,
        "required": False,
    }
    r = client.post(TWO_FACTOR, json={"password": "wrong password"})
    assert r.status_code == 403
    r = client.post(TWO_FACTOR, json={"password": PASSWORD})
    body = r.json()
    assert body["uri"] == (
        f"otpauth://totp/My%20Group%3Aann?secret={body['secret']}&issuer=My+Group&digits=6&period=30"
    )
    assert len(body["secret"]) == 32
    assert "<svg" in body["qr_svg"]

    r = client.post(f"{TWO_FACTOR}/confirm", json={"code": code_at(body["secret"], step() + 5)})
    assert r.status_code == 422
    assert r.json() == {
        "detail": "That code doesn't match. Check the time on your device and try the newest code."
    }
    assert db.execute("SELECT totp_secret FROM app_user WHERE id = %s", (uid,)).fetchone()[0] is None

    r = client.post(f"{TWO_FACTOR}/confirm", json={"code": code_at(body["secret"], step())})
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["recovery_codes"]) == 10 and len(set(out["recovery_codes"])) == 10
    assert all(len(c) == 11 and c[5] == "-" for c in out["recovery_codes"])
    assert out["status"]["enabled"] and out["status"]["recovery_codes_left"] == 10
    assert out["status"]["enabled_at"] is not None
    # The browser gets a new cookie while older credentials are retired.
    assert client.cookies["enc0re_session"] != original_cookie
    with client.browser() as old:
        old.cookies.set("enc0re_session", original_cookie)
        assert old.get("/api/session").json()["user"] is None
    assert sessions(db, uid) == 1
    assert client.get("/api/session").json()["two_factor_enabled"] is True
    assert other.get("/api/session").json()["user"] is None
    # Setting it up again while on is refused.
    r = client.post(TWO_FACTOR, json={"password": PASSWORD})
    assert r.status_code == 409
    assert r.json() == {"detail": "Two-factor login is already on."}
    other.close()


def test_confirm_without_starting(client, db):
    make_user(db, "ann")
    login(client, "ann")
    r = client.post(f"{TWO_FACTOR}/confirm", json={"code": "123456"})
    assert r.status_code == 409
    assert r.json() == {"detail": "Start the setup again."}


def test_turn_off_and_new_codes(client, db):
    uid = make_user(db, "ann")
    login(client, "ann")
    secret, codes, used = enable(client)

    body = {"password": PASSWORD, "code": code_at(secret, used + 1)}
    r = client.post(f"{TWO_FACTOR}/recovery-codes", json={**body, "password": "nope"})
    assert r.status_code == 403
    r = client.post(f"{TWO_FACTOR}/recovery-codes", json={**body, "code": codes[0]})
    assert r.status_code == 403  # new codes need an authenticator code
    assert r.json() == {"detail": "That code isn't right."}
    r = client.post(f"{TWO_FACTOR}/recovery-codes", json=body)
    assert r.status_code == 200, r.text
    new_codes = r.json()["recovery_codes"]
    assert set(new_codes).isdisjoint(codes)

    off = {"password": PASSWORD}
    assert client.request("DELETE", TWO_FACTOR, json={**off, "code": codes[1]}).status_code == 403
    r = client.request("DELETE", TWO_FACTOR, json={**off, "code": new_codes[0]})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    assert r.json()["enabled_at"] is None
    assert db.execute("SELECT totp_secret FROM app_user WHERE id = %s", (uid,)).fetchone()[0] is None
    assert db.execute("SELECT count(*) FROM recovery_code").fetchone()[0] == 0
    r = client.request("DELETE", TWO_FACTOR, json={**off, "code": "123456"})
    assert r.status_code == 409
    assert r.json() == {"detail": "Two-factor login is off."}
    client.cookies.clear()
    assert login(client, "ann")["two_factor_enabled"] is False


def test_required_two_factor_cannot_be_turned_off(client, db):
    make_user(db, "kim", role="admin")
    db.execute(
        "INSERT INTO instance_setting (key, value) VALUES ('auth.require_two_factor', '\"managers\"')"
    )
    assert login(client, "kim")["two_factor_setup_required"] is True
    assert client.get(TWO_FACTOR).json()["required"] is True
    secret, _, used = enable(client)
    assert client.get("/api/session").json()["two_factor_setup_required"] is False
    r = client.request("DELETE", TWO_FACTOR, json={"password": PASSWORD, "code": code_at(secret, used + 1)})
    assert r.status_code == 409
    assert r.json() == {"detail": "The group requires two-factor login for your account."}


def test_admin_reset(client, db):
    make_user(db, "boss", role="admin")
    ann = make_user(db, "ann")
    login(client, "ann")
    enable(client)
    r = client.post(f"/api/members/{ann}/two-factor/reset")
    assert r.status_code == 403
    assert r.json() == {"detail": "Admin permission required."}
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token")
    assert client.post(f"/api/members/{ann}/two-factor/reset", headers=ANON).status_code == 401

    login(client, "boss")
    token = "a-reset-link-token"
    db.execute(
        "INSERT INTO access_link (kind, token_hash, user_id, expires_at)"
        " VALUES ('password_reset', %s, %s, now() + interval '1 hour')",
        (hashlib.sha256(token.encode()).hexdigest(), ann),
    )
    assert client.post(f"/api/members/{ann}/two-factor/reset").status_code == 204
    assert client.get(f"/api/links/{token}").status_code == 410
    r = client.post(f"/api/members/{ann}/two-factor/reset")
    assert r.status_code == 409
    assert r.json() == {"detail": "Two-factor login is off for this member."}
    assert client.post("/api/members/999999/two-factor/reset").status_code == 404
    assert client.post("/api/members/abc/two-factor/reset").status_code == 422
    assert db.execute("SELECT totp_secret FROM app_user WHERE id = %s", (ann,)).fetchone()[0] is None
    assert sessions(db, ann) == 0
    label = db.execute(
        "SELECT target_label FROM activity_entry WHERE action = 'member.two_factor_reset'"
    ).fetchone()[0]
    assert label == "ann"


# ---------------------------------------------------------------- API tokens


def new_token(client, name="uploader", **extra):
    r = client.post("/api/account/tokens", json={"name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_token_is_shown_once_and_only_its_hash_is_stored(client, db):
    make_user(db, "ann")
    login(client, "ann")
    created = new_token(client, "my uploader")
    token = created["token"]
    assert token.startswith("pt_") and len(token) == 46
    assert created["name"] == "my uploader" and created["last_used_at"] is None
    assert created["scope"] == "read"
    assert set(created) == {"id", "name", "scope", "created_at", "last_used_at", "token"}

    listed = client.get("/api/account/tokens").json()
    assert listed == [{k: v for k, v in created.items() if k != "token"}]
    assert token not in client.get("/api/account/tokens").text
    stored = db.execute("SELECT token_hash FROM api_token").fetchone()[0]
    assert stored == hashlib.sha256(token.encode()).hexdigest()


def test_token_names_scopes_and_the_limit(client, db):
    make_user(db, "ann")
    login(client, "ann")
    r = client.post("/api/account/tokens", json={"name": "  "})
    assert r.status_code == 422
    assert r.json() == {"detail": "Give the token a name."}
    assert client.post("/api/account/tokens", json={"name": "x" * 65}).status_code == 422
    assert client.post("/api/account/tokens", json={"name": ""}).status_code == 422
    assert client.post("/api/account/tokens", json={"name": "a", "scope": "admin"}).status_code == 422
    assert new_token(client, "  trimmed  ", scope="write")["name"] == "trimmed"
    for i in range(4):
        new_token(client, f"t{i}")
    r = client.post("/api/account/tokens", json={"name": "one too many"})
    assert r.status_code == 409
    assert r.json() == {"detail": "You can have up to 5 tokens. Revoke one first."}


def test_revoking_tokens(client, db):
    make_user(db, "root", role="admin")
    ann = make_user(db, "ann")
    login(client, "ann")
    mine = new_token(client)
    assert client.delete(f"/api/account/tokens/{mine['id']}").status_code == 204
    r = client.delete(f"/api/account/tokens/{mine['id']}")
    assert r.status_code == 404
    assert r.json() == {"detail": "No such token."}
    kept = new_token(client, "kept")
    assert client.get(f"/api/members/{ann}/tokens").status_code == 403

    with client.browser() as admin:
        login(admin, "root")
        listed = admin.get(f"/api/members/{ann}/tokens").json()
        assert [t["name"] for t in listed] == ["kept"]
        assert admin.get("/api/members/999999/tokens").status_code == 404
        assert admin.delete(f"/api/members/{ann}/tokens/{kept['id']}").status_code == 204
        assert admin.delete(f"/api/members/{ann}/tokens/{kept['id']}").status_code == 404
    entry = db.execute(
        "SELECT actor_name, target_label, details FROM activity_entry"
        " WHERE action = 'member.token_revoked'"
    ).fetchone()
    assert entry == ("root", "ann", {"token": "kept"})
