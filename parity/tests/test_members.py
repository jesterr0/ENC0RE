"""Members, invites, password-reset links and avatars (from
backend/tests/test_members.py, test_invites.py and test_avatars.py)."""

import json
import re

import pytest

from conftest import MEDIA_DIR, answer, eventually, login, make_user
from test_labels_blocks import activity, as_user

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
GIF = b"GIF89a" + b"\x01" * 64


@pytest.fixture
def snapshot(snapshot):
    """Invites without a note are labelled by ID, which differs between runs."""
    def check(label, value):
        snapshot(label, json.loads(re.sub(r'"#\d+"', '"#<id>"', json.dumps(value))))
    return check


@pytest.fixture
def people(db):
    ids = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("bob", "member"), ("boss", "manager"), ("root", "admin")]}
    db.execute("UPDATE app_user SET email = 'ann@example.com', reset_requested_at = now() WHERE username = 'ann'")
    return ids


def link(r):
    """An issued link without its token (random)."""
    status, body = answer(r)
    if isinstance(body, dict) and "path" in body:
        body = {**body, "path": body["path"].rsplit("/", 1)[0] + "/<token>"}
    return [status, body]


def test_list_and_edit(client, db, people, snapshot):
    ann, boss = people["ann"], people["boss"]
    login(client, "boss")
    snapshot("manager list", answer(client.get("/api/members")))
    for label, (user, body) in {
        "deactivate member": (ann, {"is_active": False}),
        "reactivate member": (ann, {"is_active": True}),
        "role": (ann, {"role": "manager"}),
        "staff": (boss, {"is_active": False}),
        "rename": (ann, {"username": "anne"}),
        "email": (ann, {"email": None}),
        "missing": (999999, {}),
        "invalid": (ann, {"username": "a", "email": "nope", "role": "owner"}),
        "long email": (ann, {"email": "a@b." + "c" * 260}),
    }.items():
        snapshot(f"manager {label}", answer(client.patch(f"/api/members/{user}", json=body)))
    with as_user(client, "root") as root:
        snapshot("admin list", answer(root.get("/api/members")))
        for label, (user, body) in {
            "rename": (ann, {"username": "Anne"}),
            "rename same": (ann, {"username": "Anne"}),
            "rename taken": (ann, {"username": "BOB"}),
            "email": (ann, {"email": "anne@example.com"}),
            "email cleared": (ann, {"email": None}),
            "promote": (ann, {"role": "manager"}),
            "demote boss": (boss, {"role": "member", "is_active": False}),
            "last admin": (people["root"], {"role": "manager"}),
        }.items():
            snapshot(f"admin {label}", answer(root.patch(f"/api/members/{user}", json=body)))
        root.get("/api/members")
    snapshot("activity", activity(db))


def test_avatars(client, db, people, snapshot):
    login(client, "ann")
    snapshot("empty", answer(client.put("/api/account/avatar", content=b"")))
    snapshot("not an image", answer(client.put("/api/account/avatar", content=b"hello")))
    snapshot("svg", answer(client.put("/api/account/avatar", content=b"<svg></svg>")))
    snapshot("ico", answer(client.put("/api/account/avatar", content=b"\x00\x00\x01\x00" + b"\x00" * 20)))
    snapshot("too large", answer(client.put("/api/account/avatar", content=PNG + b"\x00" * (2 * 1024 * 1024))))
    snapshot("png", answer(client.put("/api/account/avatar", content=PNG)))
    with as_user(client, "bob") as bob:
        snapshot("same file", answer(bob.put("/api/account/avatar", content=PNG)))
        snapshot("list", answer(bob.get("/api/avatars")))
    png = db.execute("SELECT avatar FROM app_user WHERE username = 'ann'").fetchone()[0]
    snapshot("gif", answer(client.put("/api/account/avatar", content=GIF)))
    gif = db.execute("SELECT avatar FROM app_user WHERE username = 'ann'").fetchone()[0]
    snapshot("png kept for bob", (MEDIA_DIR / png).exists())
    served = client.get(f"/media/{gif}")
    snapshot("served", [served.status_code, served.headers["content-type"], served.content == GIF])
    snapshot("delete own", answer(client.delete("/api/account/avatar")))
    snapshot("gif reclaimed", eventually(lambda: not (MEDIA_DIR / gif).exists()))
    with as_user(client, "boss") as boss:
        snapshot("manager removes", answer(boss.delete(f"/api/members/{people['bob']}/avatar")))
        snapshot("manager removes staff", answer(boss.delete(f"/api/members/{people['root']}/avatar")))
        snapshot("missing", answer(boss.delete("/api/members/999999/avatar")))
    snapshot("png reclaimed", eventually(lambda: not (MEDIA_DIR / png).exists()))
    snapshot("member removes", answer(client.delete(f"/api/members/{people['bob']}/avatar")))
    with client.browser(same_address=False) as anon:
        snapshot("anon list", answer(anon.get("/api/avatars")))
    snapshot("activity", activity(db))


def test_reset_links(client, db, people, snapshot):
    ann = people["ann"]
    with as_user(client, "boss") as boss:
        snapshot("manager", link(boss.post(f"/api/members/{ann}/password-reset", json={})))
        snapshot("manager dismiss", answer(boss.delete(f"/api/members/{ann}/reset-request")))
    login(client, "root")
    snapshot("hours 0", answer(client.post(f"/api/members/{ann}/password-reset", json={"hours": 0})))
    snapshot("hours 73", answer(client.post(f"/api/members/{ann}/password-reset", json={"hours": 73})))
    snapshot("missing", answer(client.post("/api/members/999999/password-reset", json={})))
    snapshot("issued", link(client.post(f"/api/members/{ann}/password-reset", json={"hours": 2})))
    snapshot("request answered", db.execute(
        "SELECT reset_requested_at IS NULL FROM app_user WHERE id = %s", (ann,)).fetchone()[0])
    db.execute("UPDATE app_user SET reset_requested_at = now() WHERE id = %s", (ann,))
    snapshot("dismiss", answer(client.delete(f"/api/members/{ann}/reset-request")))
    snapshot("dismiss again", answer(client.delete(f"/api/members/{ann}/reset-request")))
    snapshot("dismiss missing", answer(client.delete("/api/members/999999/reset-request")))
    client.patch(f"/api/members/{ann}", json={"is_active": False})
    snapshot("inactive", answer(client.post(f"/api/members/{ann}/password-reset", json={})))
    snapshot("links", [list(r) for r in db.execute(
        "SELECT kind, revoked_at IS NOT NULL, extract(epoch FROM expires_at - created_at)::int "
        "FROM access_link ORDER BY id")])
    snapshot("activity", activity(db))


def test_invites(client, db, people, snapshot):
    with as_user(client, "boss") as boss:
        snapshot("member invite", link(boss.post("/api/invites", json={"note": "  for Dana  "})))
        snapshot("manager invite", link(boss.post("/api/invites", json={"role": "manager"})))
        snapshot("invalid", answer(boss.post("/api/invites", json={"role": "admin", "days": 31, "note": "x" * 201})))
        snapshot("days 0", answer(boss.post("/api/invites", json={"days": 0})))
    login(client, "root")
    snapshot("admin manager invite", link(client.post("/api/invites", json={"role": "manager", "days": 1, "note": " "})))
    snapshot("admin member invite", link(client.post("/api/invites", json={"days": 30})))
    manager_invite, member_invite, noted = (
        db.execute("SELECT id FROM access_link WHERE role = 'manager'").fetchone()[0],
        db.execute("SELECT id FROM access_link WHERE role = 'member' AND note IS NULL").fetchone()[0],
        db.execute("SELECT id FROM access_link WHERE note IS NOT NULL").fetchone()[0],
    )
    db.execute("UPDATE access_link SET expires_at = now() - interval '1 minute' WHERE id = %s", (noted,))
    with as_user(client, "boss") as boss:
        snapshot("manager list", answer(boss.get("/api/invites")))
        snapshot("manager revokes manager invite", answer(boss.post(f"/api/invites/{manager_invite}/revoke")))
        snapshot("manager revokes", answer(boss.post(f"/api/invites/{member_invite}/revoke")))
        snapshot("revoke again", answer(boss.post(f"/api/invites/{member_invite}/revoke")))
        snapshot("revoke missing", answer(boss.post("/api/invites/999999/revoke")))
    snapshot("admin revokes", answer(client.post(f"/api/invites/{manager_invite}/revoke")))
    snapshot("admin list", answer(client.get("/api/invites")))
    with as_user(client, "ann") as ann:
        snapshot("member list", answer(ann.get("/api/invites")))
        snapshot("member creates", answer(ann.post("/api/invites", json={})))
    snapshot("activity", activity(db))
