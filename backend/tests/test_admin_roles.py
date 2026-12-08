"""Admin onboarding, staff delegation, and authorization through the browser API."""

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import select

from enc0re import cli
from enc0re.models import ActivityEntry, Claim, User
from enc0re.settings import set_setting
from tests.conftest import PASSWORD, login, make_user

ANON = {"X-CSRF-Token": "anonymous"}


def sign_in(client, username):
    client.cookies.clear()
    return login(client, username)


def test_manager_can_run_moderation_but_cannot_change_access(client, db):
    admin = make_user(db, "owner", role="admin")
    manager = make_user(db, "moderator", role="manager")
    member = make_user(db, "member")
    sign_in(client, admin.username)
    assert client.patch("/api/forum/settings", json={"enabled": True}).status_code == 200
    staff = client.post("/api/invites", json={"role": "manager"}).json()
    sign_in(client, manager.username)

    assert client.get("/api/members").status_code == 200
    assert client.get("/api/invites").json() == []
    assert client.post(f"/api/invites/{staff['id']}/revoke").status_code == 403
    assert client.post("/api/invites", json={"role": "manager"}).status_code == 403
    assert client.post("/api/invites", json={"role": "admin"}).status_code == 422
    ordinary = client.post("/api/invites", json={"role": "member"})
    assert ordinary.status_code == 201
    assert client.post(f"/api/invites/{ordinary.json()['id']}/revoke").status_code == 204
    assert client.patch(f"/api/members/{member.id}", json={"is_active": False}).is_success
    assert client.patch(f"/api/members/{member.id}", json={"is_active": True}).is_success

    for path, body in (
        (f"/api/members/{member.id}", {"role": "manager", "is_active": False}),
        (f"/api/members/{admin.id}", {"is_active": False}),
        (f"/api/members/{manager.id}", {"is_active": False}),
        ("/api/group", {"name": "Unauthorized", "require_two_factor": "off"}),
        ("/api/forum/settings", {"enabled": False}),
        ("/api/branding", {"site_name": "Unauthorized"}),
        ("/api/sources/1", {"mode": "trusted"}),
    ):
        assert client.patch(path, json=body).status_code == 403, path
    assert client.get(f"/api/members/{member.id}/tokens").status_code == 403
    assert client.post(f"/api/members/{member.id}/password-reset", json={}).status_code == 403
    assert client.post(f"/api/members/{member.id}/two-factor/reset").status_code == 403
    assert client.delete(f"/api/members/{admin.id}/avatar").status_code == 403
    assert client.post("/api/catalog/refresh").status_code == 403
    assert client.post("/api/source-jobs/1/backfill").status_code == 403
    assert client.get("/api/source-jobs").status_code == 200
    assert client.get("/api/sources").status_code == 200

    category = client.post(
        "/api/forum/categories", json={"name": "Staff room", "visibility": "moderators"}
    )
    assert category.status_code == 201, category.text
    category_id = category.json()["id"]
    assert client.patch(
        f"/api/forum/categories/{category_id}", json={"visibility": "members"}
    ).is_success
    assert client.put("/api/forum/categories/order", json={"ids": [category_id]}).is_success
    assert client.delete(f"/api/forum/categories/{category_id}").status_code == 204


def test_manager_cannot_change_policy_labels_or_their_assignments(client, db):
    make_user(db, "owner", role="admin")
    manager = make_user(db, "moderator", role="manager")
    member = make_user(db, "member")
    sign_in(client, "owner")
    policy = {"name": "Forum moderator", "color": "#336699", "forum_moderator": True}
    label = client.post("/api/labels", json=policy).json()["id"]
    assignments = f"/api/members/{member.id}/labels"
    assert client.put(assignments, json={"label_ids": [label]}).is_success
    sign_in(client, manager.username)

    assert client.post("/api/labels", json={**policy, "name": "Alternate"}).status_code == 403
    assert client.patch(f"/api/labels/{label}", json={"forum_moderator": False}).status_code == 403
    assert client.delete(f"/api/labels/{label}").status_code == 403
    assert client.put(assignments, json={"label_ids": []}).status_code == 403
    ordinary = client.post("/api/labels", json={"name": "Encoder", "color": "#336699"})
    assert ordinary.status_code == 201
    ordinary_id = ordinary.json()["id"]
    assert client.patch(f"/api/labels/{ordinary_id}", json={"min_points": 5}).status_code == 403
    assert client.put(assignments, json={"label_ids": [label, ordinary_id]}).is_success
    assert (
        client.put(f"/api/members/{manager.id}/labels", json={"label_ids": [label]}).status_code
        == 403
    )


def test_staff_policy_and_read_api_compatibility(client, db):
    admin = make_user(db, "owner", role="admin")
    make_user(db, "moderator", role="manager")
    make_user(db, "member")
    sign_in(client, admin.username)
    token = client.post("/api/account/tokens", json={"name": "local tool"}).json()["token"]
    r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert (r.json()["role"], r.json()["account_role"]) == ("manager", "admin")

    set_setting(db, "auth.require_two_factor", "managers", actor_id=admin.id)
    db.commit()
    for name in (admin.username, "moderator", "member"):
        assert sign_in(client, name)["two_factor_setup_required"] is (name != "member")


def test_only_admin_can_delete_completed_claims(client, db):
    admin = make_user(db, "owner", role="admin")
    make_user(db, "moderator", role="manager")
    claim = Claim(
        member_id=admin.id,
        media_type="movie",
        tmdb_id=123,
        variant_key="res=1080p",
        title_snapshot="Finished release",
        state="completed",
    )
    db.add(claim)
    db.commit()
    path = f"/api/claims/{claim.id}"
    sign_in(client, "moderator")
    assert client.delete(path).status_code == 403
    sign_in(client, admin.username)
    assert client.delete(path).status_code == 204
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "claim.deleted"))
    assert entry.actor_id == admin.id and entry.details["state"] == "completed"


def test_role_changes_revoke_sessions_and_privileged_links(client, db):
    make_user(db, "owner", role="admin")
    assistant = make_user(db, "helper")
    member = make_user(db, "member")
    with TestClient(client.app) as helper, TestClient(client.app) as guest:
        sign_in(helper, "helper")
        sign_in(client, "owner")
        old_reset = client.post(f"/api/members/{assistant.id}/password-reset", json={}).json()
        assert client.patch(f"/api/members/{assistant.id}", json={"role": "admin"}).is_success
        assert helper.get("/api/session").json()["user"] is None
        sign_in(helper, "helper")
        invite = helper.post("/api/invites", json={"role": "manager"}).json()
        reset = helper.post(f"/api/members/{member.id}/password-reset", json={}).json()
        assert client.patch(f"/api/members/{assistant.id}", json={"role": "manager"}).is_success
        assert helper.get("/api/session").json()["user"] is None

        invite_token = invite["path"].rsplit("/", 1)[1]
        assert (
            guest.post(
                f"/api/invites/accept/{invite_token}",
                json={"username": "newmanager", "password": PASSWORD},
                headers=ANON,
            ).status_code
            == 410
        )
        for issued in (old_reset, reset):
            token = issued["path"].rsplit("/", 1)[1]
            assert (
                guest.post(
                    f"/api/password-reset/{token}", json={"password": PASSWORD}, headers=ANON
                ).status_code
                == 410
            )


def test_concurrent_self_demotions_keep_one_admin(client, db):
    owners = [make_user(db, name, role="admin").id for name in ("owner1", "owner2")]

    def demote(user_id, name):
        with TestClient(client.app) as actor:
            sign_in(actor, name)
            return actor.patch(f"/api/members/{user_id}", json={"role": "manager"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(demote, owners[0], "owner1")
        second = pool.submit(demote, owners[1], "owner2")
        assert sorted([first.result(), second.result()]) == [200, 409]
    db.expire_all()
    assert sorted(db.scalars(select(User.role)).all()) == ["admin", "manager"]


def test_cli_bootstrap_and_explicit_promotion(client, db, monkeypatch):
    make_user(db, "existing-manager", role="manager")
    monkeypatch.setenv("ENC0RE_NEW_PASSWORD", PASSWORD)
    assert cli.main(["create-manager", "new-manager"]) == 0
    assert cli.main(["promote-admin", "EXISTING-MANAGER"]) == 0
    assert sign_in(client, "existing-manager")["user"]["role"] == "admin"
    assert sign_in(client, "new-manager")["user"]["role"] == "manager"
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "member.role_changed"))
    assert entry.actor_name == "Server operator" and entry.target_label == "existing-manager"


def test_cli_first_account_is_admin_even_through_legacy_command(client, monkeypatch):
    monkeypatch.setenv("ENC0RE_NEW_PASSWORD", PASSWORD)
    assert cli.main(["create-manager", "owner"]) == 0
    assert sign_in(client, "owner")["user"]["role"] == "admin"


def test_admin_can_edit_member_identity_and_contact_email(client, db):
    make_user(db, "owner", role="admin")
    make_user(db, "moderator", role="manager")
    member = make_user(db, "member")
    path = f"/api/members/{member.id}"

    sign_in(client, "owner")
    assert (
        client.patch(path, json={"username": "OWNER", "email": "a@example.org"}).status_code == 409
    )
    response = client.patch(path, json={"username": "renamed", "email": "member@example.org"})
    assert response.status_code == 200
    assert response.json()["id"] == member.id
    assert response.json()["username"] == "renamed"
    assert response.json()["email"] == "member@example.org"

    sign_in(client, "renamed")
    sign_in(client, "moderator")
    assert all("email" not in row for row in client.get("/api/members").json())
    assert client.patch(path, json={"email": None}).status_code == 403
    assert client.patch(path, json={"username": "another"}).status_code == 403

    sign_in(client, "owner")
    assert client.patch(path, json={"email": None}).json()["email"] is None
