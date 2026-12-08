"""Member labels (docs/scope/member-labels.md)."""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from enc0re.labels import ICONS, MAX_LABELS, MAX_PER_MEMBER, slugify
from enc0re.models import MemberLabelAssignment
from tests.conftest import login, make_user
from tests.test_api_tokens import bearer, new_token

FRONTEND_ICONS = Path(__file__).parents[2] / "frontend" / "src" / "lib" / "labelIcons.ts"


@pytest.fixture
def boss(client, db):
    user = make_user(db, "boss", role="manager")
    login(client, "boss")
    return user


def add(client, name="Encoder", color="#3F9F6B", **extra):
    r = client.post("/api/labels", json={"name": name, "color": color, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def switch(client, username):
    """Sign out, then in as someone else."""
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    login(client, username)


def assign(client, user_id, *label_ids):
    return client.put(f"/api/members/{user_id}/labels", json={"label_ids": list(label_ids)})


# ---------------------------------------------------------------- definitions


def test_create_edit_and_list(client, db, boss):
    label = add(client, icon="film", colors_name=True)
    assert label["slug"] == "encoder"
    assert label["color"] == "#3f9f6b"  # stored lowercase
    assert label["icon"] == "film" and label["colors_name"] and label["visible"]
    assert label["position"] == 1

    trial = add(client, "Trial", "#aa8800")
    assert trial["position"] == 2

    r = client.patch(f"/api/labels/{trial['id']}", json={"name": "On trial", "icon": "hourglass"})
    assert r.status_code == 200, r.text
    assert r.json()["slug"] == "on-trial" and r.json()["icon"] == "hourglass"
    # null clears the icon; other fields stay.
    r = client.patch(f"/api/labels/{trial['id']}", json={"icon": None})
    assert r.json()["icon"] is None and r.json()["name"] == "On trial"

    body = client.get("/api/labels").json()
    assert [x["name"] for x in body["labels"]] == ["Encoder", "On trial"]
    assert body["icons"] == list(ICONS)
    assert body["max_labels"] == MAX_LABELS and body["max_per_member"] == MAX_PER_MEMBER


def test_validation(client, db, boss):
    add(client)
    assert (
        client.post("/api/labels", json={"name": "encoder", "color": "#000000"}).status_code == 409
    )
    assert client.post("/api/labels", json={"name": "  ", "color": "#000000"}).status_code == 422
    assert (
        client.post("/api/labels", json={"name": "x" * 33, "color": "#000000"}).status_code == 422
    )
    for color in ("red", "#fff", "#12345g", ""):
        r = client.post("/api/labels", json={"name": "Other", "color": color})
        assert r.status_code == 422, color
    r = client.post("/api/labels", json={"name": "Other", "color": "#000000", "icon": "skull"})
    assert r.status_code == 422 and "Unknown icon" in r.json()["detail"]
    make_user(db, "owner", role="admin")
    switch(client, "owner")
    r = client.post("/api/labels", json={"name": "Other", "color": "#000000", "min_points": -1})
    assert r.status_code == 422


def test_limit_of_labels(client, db, boss):
    for i in range(MAX_LABELS):
        add(client, f"Label {i}")
    r = client.post("/api/labels", json={"name": "One more", "color": "#000000"})
    assert r.status_code == 409


def test_slugs():
    assert slugify("Encoder") == "encoder"
    assert slugify("Café Staff!") == "cafe-staff"
    assert slugify("★★") == "label"


def test_slugs_stay_unique(client, db, boss):
    a = add(client, "Staff")
    b = add(client, "Staff!")
    assert (a["slug"], b["slug"]) == ("staff", "staff-2")


def test_reorder(client, db, boss):
    a, b, c = add(client, "A"), add(client, "B"), add(client, "C")
    r = client.put("/api/labels/order", json={"ids": [c["id"], a["id"], b["id"]]})
    assert r.status_code == 204, r.text
    assert [x["name"] for x in client.get("/api/labels").json()["labels"]] == ["C", "A", "B"]
    # Every label once, nothing else.
    assert client.put("/api/labels/order", json={"ids": [c["id"], a["id"]]}).status_code == 422
    assert (
        client.put("/api/labels/order", json={"ids": [a["id"], a["id"], b["id"]]}).status_code
        == 422
    )


def test_delete_removes_assignments(client, db, boss):
    ann = make_user(db, "ann")
    label = add(client)
    assert assign(client, ann.id, label["id"]).status_code == 200
    assert client.get("/api/labels").json()["labels"][0]["member_count"] == 1
    assert client.delete(f"/api/labels/{label['id']}").status_code == 204
    assert db.scalar(select(MemberLabelAssignment)) is None
    assert client.delete(f"/api/labels/{label['id']}").status_code == 404


# ---------------------------------------------------------------- assignment


def test_assignment_records_who_and_when(client, db, boss):
    ann = make_user(db, "ann")
    enc, trial = add(client), add(client, "Trial", "#aa8800")
    r = assign(client, ann.id, trial["id"], enc["id"])
    assert r.status_code == 200, r.text
    # Display order, with the manager who added them.
    assert [(a["label_id"], a["assigned_by"]) for a in r.json()] == [
        (enc["id"], "boss"),
        (trial["id"], "boss"),
    ]
    first = {a["label_id"]: a["assigned_at"] for a in r.json()}

    # Keeping a label keeps its record; dropping one removes it.
    r = assign(client, ann.id, enc["id"])
    assert [a["assigned_at"] for a in r.json()] == [first[enc["id"]]]

    members = {m["username"]: m for m in client.get("/api/members").json()}
    assert [a["label_id"] for a in members["ann"]["labels"]] == [enc["id"]]
    assert members["boss"]["labels"] == []
    assert client.get("/api/labels").json()["members"] == {"ann": [enc["id"]]}


def test_assignment_limits(client, db, boss):
    ann = make_user(db, "ann")
    ids = [add(client, f"L{i}")["id"] for i in range(MAX_PER_MEMBER + 1)]
    assert assign(client, ann.id, *ids[:MAX_PER_MEMBER]).status_code == 200
    assert assign(client, ann.id, *ids).status_code == 422
    assert assign(client, ann.id, 999_999).status_code == 422
    assert assign(client, 999_999, ids[0]).status_code == 404


def test_members_cannot_manage_labels(client, db):
    make_user(db, "boss", role="manager")
    ann = make_user(db, "ann")
    login(client, "boss")
    label = add(client)
    switch(client, "ann")
    assert client.post("/api/labels", json={"name": "X", "color": "#000000"}).status_code == 403
    assert client.patch(f"/api/labels/{label['id']}", json={"name": "Y"}).status_code == 403
    assert client.delete(f"/api/labels/{label['id']}").status_code == 403
    assert client.put("/api/labels/order", json={"ids": [label["id"]]}).status_code == 403
    assert assign(client, ann.id, label["id"]).status_code == 403
    assert client.get("/api/labels").status_code == 200


def test_signed_out_gets_nothing(client):
    assert client.get("/api/labels").status_code == 401


# ---------------------------------------------------------------- visibility


def test_hidden_labels_show_only_to_managers(client, db, boss):
    ann = make_user(db, "ann")
    shown = add(client, "Encoder")
    hidden = add(client, "Watch", "#cc0000", visible=False)
    assign(client, ann.id, shown["id"], hidden["id"])

    as_manager = client.get("/api/labels").json()
    assert [x["name"] for x in as_manager["labels"]] == ["Encoder", "Watch"]
    assert as_manager["members"] == {"ann": [shown["id"], hidden["id"]]}

    switch(client, "ann")
    as_member = client.get("/api/labels").json()
    assert [x["name"] for x in as_member["labels"]] == ["Encoder"]
    assert as_member["labels"][0]["member_count"] == 0  # counts are for managers
    assert as_member["members"] == {"ann": [shown["id"]]}


def test_read_api_lists_visible_labels_only(client, db):
    with TestClient(client.app) as anon:
        boss = make_user(db, "boss", role="admin")
        login(client, "boss")
        shown = add(client, "Staff", "#3366ff", icon="shield")
        hidden = add(client, "Watch", "#cc0000", visible=False)
        assign(client, boss.id, hidden["id"], shown["id"])
        token = new_token(client)["token"]
        body = anon.get("/api/v1/me", headers=bearer(token)).json()
        # Even a manager's token sees only visible labels.
        assert body["labels"] == [{"name": "Staff", "color": "#3366ff", "icon": "shield"}]


# ---------------------------------------------------------------- frontend


def test_frontend_icon_map_matches():
    names = re.findall(r"^\t'([a-z0-9-]+)':", FRONTEND_ICONS.read_text(encoding="utf-8"), re.M)
    assert sorted(names) == sorted(ICONS)
