"""Milestone 2.1: invites, Admin-issued password resets, member management."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import text

from tests.conftest import PASSWORD, login, make_user

ANON = {"X-CSRF-Token": "anonymous"}
NEW_PASSWORD = "a brand new passphrase"


def manager_client(client, db, name="boss", *, role="manager") -> TestClient:
    make_user(db, name, role=role)
    login(client, name)
    return client


def fresh_client() -> TestClient:
    from enc0re.web.app import create_app

    return TestClient(create_app())


def token_of(path: str) -> str:
    return path.rsplit("/", 1)[1]


# ---------------------------------------------------------------- invites


def test_invite_lifecycle(client, db):
    manager_client(client, db)
    r = client.post("/api/invites", json={"role": "member", "days": 3, "note": "for Sam"})
    assert r.status_code == 201, r.text
    path = r.json()["path"]
    assert path.startswith("/join/")
    token = token_of(path)

    with fresh_client() as guest:
        info = guest.get(f"/api/links/{token}")
        assert info.status_code == 200
        assert info.json()["kind"] == "invite"

        r = guest.post(
            f"/api/invites/accept/{token}",
            json={"username": "sam", "password": PASSWORD},
            headers=ANON,
        )
        assert r.status_code == 201, r.text
        assert r.json()["user"]["role"] == "member"
        assert guest.get("/api/session").json()["user"]["username"] == "sam"

    with fresh_client() as other:
        assert other.get(f"/api/links/{token}").status_code == 410
        r = other.post(
            f"/api/invites/accept/{token}",
            json={"username": "sam2", "password": PASSWORD},
            headers=ANON,
        )
        assert r.status_code == 410

    invites = client.get("/api/invites").json()
    assert invites[0]["status"] == "used"
    assert invites[0]["used_by"] == "sam"
    assert invites[0]["note"] == "for Sam"


def test_invite_can_be_redeemed_only_once_under_concurrency(client, db):
    manager_client(client, db)
    token = token_of(client.post("/api/invites", json={}).json()["path"])

    def attempt(i: int) -> int:
        with fresh_client() as c:
            return c.post(
                f"/api/invites/accept/{token}",
                json={"username": f"racer{i}", "password": PASSWORD},
                headers=ANON,
            ).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))
    assert sorted(codes) == [201, 410, 410, 410, 410, 410]
    assert (
        db.execute(text("SELECT count(*) FROM app_user WHERE username LIKE 'racer%'")).scalar() == 1
    )


def test_taken_username_keeps_invite_usable(client, db):
    manager_client(client, db)
    make_user(db, "Taken")
    token = token_of(client.post("/api/invites", json={}).json()["path"])
    with fresh_client() as guest:
        r = guest.post(
            f"/api/invites/accept/{token}",
            json={"username": "taken", "password": PASSWORD},
            headers=ANON,
        )
        assert r.status_code == 409
        r = guest.post(
            f"/api/invites/accept/{token}",
            json={"username": "fresh", "password": PASSWORD},
            headers=ANON,
        )
        assert r.status_code == 201


def test_short_password_keeps_invite_usable(client, db):
    manager_client(client, db)
    token = token_of(client.post("/api/invites", json={}).json()["path"])
    with fresh_client() as guest:
        r = guest.post(
            f"/api/invites/accept/{token}",
            json={"username": "kim", "password": "short"},
            headers=ANON,
        )
        assert r.status_code == 422
        assert guest.get(f"/api/links/{token}").status_code == 200


def test_revoked_and_expired_invites_are_rejected(client, db):
    manager_client(client, db)
    revoked = client.post("/api/invites", json={}).json()
    expired = client.post("/api/invites", json={}).json()
    assert client.post(f"/api/invites/{revoked['id']}/revoke").status_code == 204
    db.execute(
        text("UPDATE access_link SET expires_at = :t WHERE id = :id"),
        {"t": datetime.now(UTC) - timedelta(minutes=1), "id": expired["id"]},
    )
    db.commit()

    with fresh_client() as guest:
        for issued in (revoked, expired):
            r = guest.post(
                f"/api/invites/accept/{token_of(issued['path'])}",
                json={"username": "late", "password": PASSWORD},
                headers=ANON,
            )
            assert r.status_code == 410
    statuses = {i["id"]: i["status"] for i in client.get("/api/invites").json()}
    assert statuses == {revoked["id"]: "revoked", expired["id"]: "expired"}


def test_manager_invite_creates_manager(client, db):
    manager_client(client, db, role="admin")
    token = token_of(client.post("/api/invites", json={"role": "manager"}).json()["path"])
    with fresh_client() as guest:
        r = guest.post(
            f"/api/invites/accept/{token}",
            json={"username": "deputy", "password": PASSWORD},
            headers=ANON,
        )
        assert r.json()["user"]["role"] == "manager"


def test_membership_endpoints_require_manager(client, db):
    assert client.get("/api/members").status_code == 401
    make_user(db, "plain")
    login(client, "plain")
    assert client.get("/api/members").status_code == 403
    assert client.get("/api/invites").status_code == 403
    assert client.post("/api/invites", json={}).status_code == 403


# ---------------------------------------------------------------- password reset


def test_password_reset_flow(client, db):
    manager_client(client, db, role="admin")
    member = make_user(db, "forgetful")
    with fresh_client() as old_device:
        login(old_device, "forgetful")
        api_token = old_device.post("/api/account/tokens", json={"name": "Before reset"}).json()[
            "token"
        ]

        first = client.post(f"/api/members/{member.id}/password-reset", json={}).json()
        second = client.post(f"/api/members/{member.id}/password-reset", json={"hours": 2}).json()

        with fresh_client() as guest:
            info = guest.get(f"/api/links/{token_of(second['path'])}").json()
            assert info == {
                "kind": "password_reset",
                "role": None,
                "username": "forgetful",
                "group_name": "",
            }
            # Issuing a second link revoked the first.
            assert guest.get(f"/api/links/{token_of(first['path'])}").status_code == 410

            r = guest.post(
                f"/api/password-reset/{token_of(second['path'])}",
                json={"password": NEW_PASSWORD},
                headers=ANON,
            )
            assert r.status_code == 200, r.text
            assert guest.get("/api/session").json()["user"]["username"] == "forgetful"

        # Every other session was ended.
        assert old_device.get("/api/session").json()["user"] is None
        assert (
            old_device.get(
                "/api/v1/me", headers={"Authorization": f"Bearer {api_token}"}
            ).status_code
            == 401
        )

    with fresh_client() as c:
        bad = c.post(
            "/api/auth/login", json={"username": "forgetful", "password": PASSWORD}, headers=ANON
        )
        assert bad.status_code == 401
        login(c, "forgetful", NEW_PASSWORD)


def test_reset_link_cannot_be_used_as_invite(client, db):
    manager_client(client, db, role="admin")
    member = make_user(db, "someone")
    path = client.post(f"/api/members/{member.id}/password-reset", json={}).json()["path"]
    with fresh_client() as guest:
        r = guest.post(
            f"/api/invites/accept/{token_of(path)}",
            json={"username": "intruder", "password": PASSWORD},
            headers=ANON,
        )
        assert r.status_code == 410


# ---------------------------------------------------------------- member management


def test_last_active_admin_is_protected(client, db):
    manager_client(client, db, role="admin")
    me = client.get("/api/session").json()["user"]
    r = client.patch(f"/api/members/{me['id']}", json={"role": "member"})
    assert r.status_code == 409
    r = client.patch(f"/api/members/{me['id']}", json={"is_active": False})
    assert r.status_code == 409

    make_user(db, "second", role="admin")
    r = client.patch(f"/api/members/{me['id']}", json={"role": "member"})
    assert r.status_code == 200
    assert r.json()["role"] == "member"


def test_deactivating_a_member_ends_their_sessions(client, db):
    manager_client(client, db, role="admin")
    member = make_user(db, "leaver")
    with fresh_client() as theirs:
        login(theirs, "leaver")
        r = client.patch(f"/api/members/{member.id}", json={"is_active": False})
        assert r.status_code == 200
        assert r.json()["is_active"] is False
        assert theirs.get("/api/session").json()["user"] is None

    assert client.post(f"/api/members/{member.id}/password-reset", json={}).status_code == 409


def test_member_list_counts_active_claims(client, db):
    from enc0re.models import Claim

    manager_client(client, db)
    member = make_user(db, "busy")
    for state, n in (("active", 1), ("completed", 2)):
        db.add(
            Claim(
                member_id=member.id,
                media_type="movie",
                tmdb_id=n,
                variant_key="res=1080p",
                title_snapshot="x",
                state=state,
            )
        )
    db.commit()
    members = {m["username"]: m for m in client.get("/api/members").json()}
    assert members["busy"]["active_claims"] == 1
    assert members["boss"]["role"] == "manager"


def test_member_list_shows_last_seen(client, db):
    from enc0re.auth.sessions import TOUCH_INTERVAL
    from enc0re.models import User, UserSession

    manager_client(client, db)
    member = make_user(db, "regular")
    with fresh_client() as theirs:
        login(theirs, "regular")
        db.refresh(member)
        assert member.last_seen_at == member.last_login_at

        # A visit after the touch interval moves last seen, not last sign-in.
        old = datetime.now(UTC) - TOUCH_INTERVAL - timedelta(minutes=1)
        db.execute(
            text("UPDATE user_session SET last_seen_at = :t WHERE user_id = :u"),
            {"t": old, "u": member.id},
        )
        db.execute(
            text("UPDATE app_user SET last_seen_at = :t, last_login_at = :t WHERE id = :u"),
            {"t": old, "u": member.id},
        )
        db.commit()
        assert theirs.get("/api/session").json()["user"]["username"] == "regular"

    db.expire_all()
    seen = db.get(User, member.id)
    assert seen.last_seen_at > seen.last_login_at
    assert db.query(UserSession).filter_by(user_id=member.id).one().last_seen_at > old
    members = {m["username"]: m for m in client.get("/api/members").json()}
    assert members["regular"]["last_seen_at"] is not None
    assert members["regular"]["last_seen_at"] != members["regular"]["last_login_at"]
