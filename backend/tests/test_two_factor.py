"""Two-factor login (docs/scope/two-factor.md)."""

import base64

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from enc0re import cli
from enc0re.auth import totp
from enc0re.models import ActivityEntry, LoginChallenge, RecoveryCode, User, UserSession
from enc0re.settings import set_setting
from enc0re.web.security import FailureLimiter
from tests.conftest import PASSWORD, login, make_user

ANON = {"X-CSRF-Token": "anonymous"}
STEP = 60_000_000


@pytest.fixture
def clock(monkeypatch):
    """The TOTP step the server sees; tests move it by hand."""
    state = {"step": STEP}
    monkeypatch.setattr(totp, "current_step", lambda now=None: state["step"])
    return state


def enable(client: TestClient, clock) -> tuple[str, list[str]]:
    """Turn two-factor on for the logged-in client. Returns the key and recovery codes."""
    r = client.post("/api/account/two-factor", json={"password": PASSWORD})
    assert r.status_code == 200, r.text
    secret = r.json()["secret"]
    r = client.post(
        "/api/account/two-factor/confirm", json={"code": totp.code_at(secret, clock["step"])}
    )
    assert r.status_code == 200, r.text
    return secret, r.json()["recovery_codes"]


def password_step(client: TestClient, username: str) -> str:
    """Log in with the password; returns the challenge."""
    client.cookies.clear()
    r = client.post(
        "/api/auth/login", json={"username": username, "password": PASSWORD}, headers=ANON
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"two_factor": True, "challenge": body["challenge"]}
    assert "enc0re_session" not in client.cookies
    return body["challenge"]


def code_step(client: TestClient, challenge: str, code: str):
    return client.post(
        "/api/auth/login/two-factor", json={"challenge": challenge, "code": code}, headers=ANON
    )


def sessions(db, user_id: int) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).where(UserSession.user_id == user_id))


# ---------------------------------------------------------------- TOTP


def test_rfc_6238_vectors():
    # RFC 6238 appendix B, SHA-1 (8 digits there; the last six are the 6-digit code).
    secret = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
    for t, want in [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ]:
        assert totp.code_at(secret, t // 30) == want[-6:]


def test_drift_reuse_and_bad_input(clock):
    secret = totp.new_secret()
    at = lambda offset: totp.code_at(secret, STEP + offset)  # noqa: E731
    assert totp.matching_step(secret, at(0), None) == STEP
    assert totp.matching_step(secret, at(-1), None) == STEP - 1
    assert totp.matching_step(secret, at(1), None) == STEP + 1
    assert totp.matching_step(secret, at(-2), None) is None
    assert totp.matching_step(secret, at(2), None) is None
    # Used once: a code at or before the last accepted step is refused.
    assert totp.matching_step(secret, at(0), STEP) is None
    assert totp.matching_step(secret, at(1), STEP) == STEP + 1
    assert totp.matching_step(secret, f" {at(0)[:3]} {at(0)[3:]} ", None) == STEP
    for bad in ["", "12345", "1234567", "abcdef", "12345x"]:
        assert totp.matching_step(secret, bad, None) is None


# ---------------------------------------------------------------- turning it on


def test_enrolment(client, db, clock):
    user = make_user(db, "ann")
    login(client, "ann")
    other = TestClient(client.app)
    login(other, "ann")
    assert sessions(db, user.id) == 2
    original_cookie = client.cookies["enc0re_session"]
    token = client.post("/api/account/tokens", json={"name": "Before enrollment"}).json()["token"]

    assert client.get("/api/account/two-factor").json()["enabled"] is False
    r = client.post("/api/account/two-factor", json={"password": "wrong password"})
    assert r.status_code == 403
    r = client.post("/api/account/two-factor", json={"password": PASSWORD})
    body = r.json()
    assert body["uri"].startswith("otpauth://totp/") and body["secret"] in body["uri"]
    assert body["qr_svg"].startswith("<svg")

    wrong = totp.code_at(body["secret"], STEP + 5)
    r = client.post("/api/account/two-factor/confirm", json={"code": wrong})
    assert r.status_code == 422
    db.expire_all()
    assert db.get(User, user.id).totp_secret is None

    r = client.post(
        "/api/account/two-factor/confirm", json={"code": totp.code_at(body["secret"], STEP)}
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["recovery_codes"]) == 10 and len(set(out["recovery_codes"])) == 10
    assert out["status"]["enabled"] and out["status"]["recovery_codes_left"] == 10
    # The browser gets a new cookie while older credentials are retired.
    assert client.cookies["enc0re_session"] != original_cookie
    with TestClient(client.app, cookies={"enc0re_session": original_cookie}) as old:
        assert old.get("/api/session").json()["user"] is None
    assert client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert sessions(db, user.id) == 1
    assert client.get("/api/session").json()["two_factor_enabled"] is True
    assert other.get("/api/session").json()["user"] is None
    # Setting it up again while on is refused.
    assert client.post("/api/account/two-factor", json={"password": PASSWORD}).status_code == 409


# ---------------------------------------------------------------- logging in


def test_login_without_two_factor_is_unchanged(client, db):
    make_user(db, "ann")
    assert login(client, "ann")["two_factor_enabled"] is False


def test_login_with_a_code(client, db, clock):
    make_user(db, "ann")
    login(client, "ann")
    secret, _ = enable(client, clock)
    challenge = password_step(client, "ann")
    # The code from the step used to turn it on is spent; the next one works.
    assert code_step(client, challenge, totp.code_at(secret, STEP)).status_code == 401
    r = code_step(client, challenge, totp.code_at(secret, STEP + 1))
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "ann"
    assert client.get("/api/session").json()["user"]["username"] == "ann"
    # The challenge is used up.
    client.cookies.clear()
    assert code_step(client, challenge, totp.code_at(secret, STEP + 1)).status_code == 410


def test_wrong_codes_count_and_end_the_challenge(client, db, clock):
    make_user(db, "ann")
    login(client, "ann")
    secret, _ = enable(client, clock)
    challenge = password_step(client, "ann")
    for _ in range(totp.CHALLENGE_ATTEMPTS):
        assert code_step(client, challenge, "000000").status_code == 401
    # Spent after five tries, even with the right code.
    assert code_step(client, challenge, totp.code_at(secret, STEP + 1)).status_code == 410
    # Wrong codes count on the failed-login limit (10 per address).
    for _ in range(totp.CHALLENGE_ATTEMPTS):
        assert code_step(client, password_step(client, "ann"), "000000").status_code == 401
    r = client.post("/api/auth/login", json={"username": "ann", "password": PASSWORD}, headers=ANON)
    assert r.status_code == 429


def test_expired_and_deactivated_challenges(client, db, clock):
    make_user(db, "ann")
    login(client, "ann")
    secret, _ = enable(client, clock)
    challenge = password_step(client, "ann")
    db.execute(LoginChallenge.__table__.update().values(expires_at=func.now()))
    db.commit()
    assert code_step(client, challenge, totp.code_at(secret, STEP + 1)).status_code == 410

    challenge = password_step(client, "ann")
    db.execute(User.__table__.update().where(User.username == "ann").values(is_active=False))
    db.commit()
    assert code_step(client, challenge, totp.code_at(secret, STEP + 1)).status_code == 410


def test_recovery_code_works_once(client, db, clock):
    make_user(db, "ann")
    login(client, "ann")
    _, codes = enable(client, clock)
    r = code_step(client, password_step(client, "ann"), codes[0].upper())
    assert r.status_code == 200, r.text
    assert client.get("/api/account/two-factor").json()["recovery_codes_left"] == 9
    assert code_step(client, password_step(client, "ann"), codes[0]).status_code == 401
    # Without the dash works too.
    assert code_step(client, password_step(client, "ann"), codes[1].replace("-", "")).is_success


def test_reset_link_asks_for_the_code(client, db, clock):
    make_user(db, "boss", role="admin")
    ann = make_user(db, "ann")
    login(client, "ann")
    secret, _ = enable(client, clock)
    client.cookies.clear()
    login(client, "boss")
    path = client.post(f"/api/members/{ann.id}/password-reset", json={}).json()["path"]
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token")
    previous_challenge = password_step(client, "ann")
    r = client.post(
        f"/api{path.replace('/reset/', '/password-reset/')}",
        json={"password": "a brand new password"},
        headers=ANON,
    )
    assert r.status_code == 200, r.text
    assert r.json()["two_factor"] is True
    assert client.get("/api/session").json()["user"] is None
    code = totp.code_at(secret, STEP + 1)
    assert code_step(client, previous_challenge, code).status_code == 410
    r = code_step(client, r.json()["challenge"], code)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- off, new codes


def test_turn_off_and_new_codes(client, db, clock):
    user = make_user(db, "ann")
    login(client, "ann")
    secret, codes = enable(client, clock)

    body = {"password": PASSWORD, "code": totp.code_at(secret, STEP + 1)}
    r = client.post("/api/account/two-factor/recovery-codes", json={**body, "password": "nope"})
    assert r.status_code == 403
    r = client.post("/api/account/two-factor/recovery-codes", json={**body, "code": codes[0]})
    assert r.status_code == 403  # new codes need an authenticator code
    r = client.post("/api/account/two-factor/recovery-codes", json=body)
    assert r.status_code == 200, r.text
    new_codes = r.json()["recovery_codes"]
    assert set(new_codes).isdisjoint(codes)

    # Old recovery codes stopped working; a new one turns two-factor off.
    off = {"password": PASSWORD}
    assert (
        client.request(
            "DELETE", "/api/account/two-factor", json={**off, "code": codes[1]}
        ).status_code
        == 403
    )
    r = client.request("DELETE", "/api/account/two-factor", json={**off, "code": new_codes[0]})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is False
    db.expire_all()
    assert db.get(User, user.id).totp_secret is None
    assert db.scalar(select(func.count()).select_from(RecoveryCode)) == 0
    client.cookies.clear()
    assert login(client, "ann")["two_factor_enabled"] is False


def test_factor_attempt_limit_applies_across_account_settings(client, db, clock):
    make_user(db, "ann")
    login(client, "ann")
    secret, _ = enable(client, clock)
    client.app.state.login_limiter = FailureLimiter(1, 900)

    rejected = client.post(
        "/api/account/two-factor/recovery-codes",
        json={"password": PASSWORD, "code": "not-a-code"},
    )
    assert rejected.status_code == 403

    locked = client.request(
        "DELETE",
        "/api/account/two-factor",
        json={"password": PASSWORD, "code": totp.code_at(secret, STEP + 1)},
    )
    assert locked.status_code == 429
    assert int(locked.headers["Retry-After"]) > 0
    assert client.get("/api/account/two-factor").json()["enabled"] is True


# ---------------------------------------------------------------- manager reset


def test_admin_reset(client, db, clock):
    make_user(db, "boss", role="admin")
    ann = make_user(db, "ann")
    login(client, "ann")
    enable(client, clock)
    assert client.post(f"/api/members/{ann.id}/two-factor/reset").status_code == 403
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token")
    assert client.post(f"/api/members/{ann.id}/two-factor/reset", headers=ANON).status_code == 401

    login(client, "boss")
    members = {m["username"]: m for m in client.get("/api/members").json()}
    assert members["ann"]["two_factor_enabled"] is True
    link = client.post(f"/api/members/{ann.id}/password-reset", json={}).json()["path"]
    assert client.post(f"/api/members/{ann.id}/two-factor/reset").status_code == 204
    link_token = link.rsplit("/", 1)[1]
    assert client.get(f"/api/links/{link_token}").status_code == 410
    assert client.post(f"/api/members/{ann.id}/two-factor/reset").status_code == 409
    db.expire_all()
    assert db.get(User, ann.id).totp_secret is None
    assert sessions(db, ann.id) == 0
    entry = db.scalar(
        select(ActivityEntry).where(ActivityEntry.action == "member.two_factor_reset")
    )
    assert entry.target_label == "ann"


# ---------------------------------------------------------------- requiring it


def test_requirement_gates_everything_but_setup(client, db, clock):
    boss = make_user(db, "boss", role="admin")
    make_user(db, "ann")
    login(client, "boss")
    # Can't require it of managers before having it yourself.
    r = client.patch("/api/group", json={"require_two_factor": "managers"})
    assert r.status_code == 409
    enable(client, clock)
    r = client.patch("/api/group", json={"require_two_factor": "managers"})
    assert r.status_code == 200 and r.json()["require_two_factor"] == "managers"
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "settings.group"))
    assert entry.details["changes"]["auth.require_two_factor"] == ["off", "managers"]

    # Members are unaffected by "managers".
    member = TestClient(client.app)
    login(member, "ann")
    assert member.get("/api/me/claims").status_code == 200

    # A manager without it: only session, logout and the setup routes.
    make_user(db, "kim", role="admin")
    kim = TestClient(client.app)
    assert login(kim, "kim")["two_factor_setup_required"] is True
    r = kim.get("/api/me/claims")
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "two_factor_setup_required"
    assert kim.get("/api/members").status_code == 403
    assert kim.get("/api/account/two-factor").json()["required"] is True
    enable(kim, clock)
    assert kim.get("/api/members").status_code == 200
    assert kim.get("/api/session").json()["two_factor_setup_required"] is False
    # Required: it can't be turned off.
    r = kim.request(
        "DELETE",
        "/api/account/two-factor",
        json={"password": PASSWORD, "code": totp.code_at(kim_secret(db), STEP + 1)},
    )
    assert r.status_code == 409

    # "everyone" reaches members too; logout still works.
    set_setting(db, "auth.require_two_factor", "everyone", actor_id=boss.id)
    db.commit()
    assert member.get("/api/me/claims").status_code == 403
    assert member.post("/api/auth/logout").status_code == 204


def kim_secret(db) -> str:
    db.expire_all()
    return db.scalar(select(User.totp_secret).where(User.username == "kim"))


# ---------------------------------------------------------------- CLI


def test_cli_reset(client, db, clock, capsys):
    ann = make_user(db, "ann")
    login(client, "ann")
    enable(client, clock)
    assert cli.main(["reset-two-factor", "ANN"]) == 0
    db.expire_all()
    assert db.get(User, ann.id).totp_secret is None
    assert sessions(db, ann.id) == 0
    assert cli.main(["reset-two-factor", "nobody"]) == 1
