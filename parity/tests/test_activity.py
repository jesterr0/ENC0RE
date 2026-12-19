"""The manager activity log: filters, pages and refusals (from
backend/tests/test_activity.py)."""

import json

import pytest

from conftest import answer, login, make_user


@pytest.fixture
def log(db):
    """Entries on known days, by three accounts (one since deleted)."""
    ids = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("Boss", "manager"), ("root", "admin"), ("gone", "manager")]}
    entries = [
        ("2026-03-01T10:00:00Z", "root", "settings.group", "site", None, "", {"changes": {"name": ["a", "b"]}}),
        ("2026-03-01T23:59:59Z", "Boss", "member.invited", "invite", 7, "#7", {"days": 1, "role": "member"}),
        ("2026-03-02T00:00:00Z", "Boss", "label.created", "label", 3, "Encoders", {}),
        ("2026-03-02T12:00:00Z", "root", "label.edited", "label", 3, "Top encoders", {"changes": {}}),
        ("2026-03-03T08:00:00Z", "gone", "block.set", "movie", 550, "Fight Club (1999)", {"reason": "x"}),
        ("2026-03-04T09:00:00Z", "root", "member.role_changed", "member", ids["ann"], "ann", {"changes": {"role": ["member", "manager"]}}),
        ("2026-03-04T09:00:00Z", "Boss", "member.username_changed", "member", ids["ann"], "annie", {}),
    ]
    for at, actor, action, kind, target, label, details in entries:
        db.execute(
            "INSERT INTO activity_entry (at, actor_id, actor_name, action, target_type, target_id, target_label, details)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
            (at, ids[actor], actor, action, kind, target, label, json.dumps(details)),
        )
    for n in range(55):
        db.execute(
            "INSERT INTO activity_entry (at, actor_id, actor_name, action, target_type, target_label)"
            " VALUES (timestamptz '2026-01-01T00:00:00Z' + %s * interval '1 minute', %s, 'root', 'forum.topic_moderated',"
            " 'forum_topic', 'Topic')",
            (n, ids["root"]),
        )
    db.execute("DELETE FROM app_user WHERE username = 'gone'")
    return ids


def items(r):
    if r.status_code != 200:
        return answer(r)
    body = r.json()
    return {**body, "items": [[e["action"], e["actor_name"], e["target_label"], e["at"]] for e in body["items"]]}


def test_list_and_filters(client, log, snapshot):
    login(client, "Boss")
    snapshot("first page", answer(client.get("/api/activity")))
    snapshot("second page", items(client.get("/api/activity", params={"page": 2})))
    snapshot("past the end", items(client.get("/api/activity", params={"page": 9})))
    ann = log["ann"]
    for label, params in {
        "area": {"area": "labels"},
        "area forum": {"area": "forum", "page": "2"},
        "actor": {"actor": log["Boss"]},
        "actor with spaces": {"actor": f" {log['Boss']} "},
        "target type": {"target": "label"},
        "target": {"target": f"member:{ann}"},
        "target python int": {"target": f"member: +{ann}"},
        "target nothing": {"target": "member:999999"},
        "empty target": {"target": ""},
        "member colon": {"target": "member:"},
        "one day": {"from": "2026-03-02", "to": "2026-03-02"},
        "from": {"from": "2026-03-04"},
        "to": {"to": "2026-03-01"},
        "midnight datetime": {"from": "2026-03-02T00:00:00+05:00"},
        "unix day": {"to": str(86400 * 20513)},
        "reversed": {"from": "2026-03-04", "to": "2026-03-01"},
        "everything": {"area": "members", "actor": log["root"], "target": f"member:{ann}", "from": "2026-03-04"},
    }.items():
        snapshot(label, items(client.get("/api/activity", params=params)))


def test_refusals(client, log, snapshot):
    assert client.get("/api/activity").status_code == 401
    with client.browser(same_address=False) as ann:
        login(ann, "ann")
        snapshot("member", answer(ann.get("/api/activity")))
    login(client, "Boss")
    for label, params in {
        "area": {"area": "nope"},
        "target type": {"target": "planet:1"},
        "target number": {"target": "member:abc"},
        "target float": {"target": "member:1.5"},
        "target underscores": {"target": "member:1__0"},
        "long target": {"target": "member:" + "1" * 40},
        "actor": {"actor": "x"},
        "page zero": {"page": 0},
        "page huge": {"page": 100001},
        "page text": {"page": "one"},
        "several": {"actor": "x", "page": 0, "from": "2026-13-01", "to": "nope"},
        "area and target": {"area": "nope", "target": "planet"},
        "bad area, bad date": {"area": "nope", "from": "x"},
    }.items():
        snapshot(label, answer(client.get("/api/activity", params=params)))
    for value in ["x", "", "2026-1-1", "2026/01/01", "2026-02-30", "2026-01-01T01:00", "2026-01-01Z",
                  "2026-01-01T00:00:00+24:00", "0000-01-01", "86400.5", "-1", "20260101", "2026-01-01T00:00:00.",
                  "2026-01-01T00:00:00 ", "2026-01-01T0", "2026-01-01T25:00"]:
        snapshot(f"from {value!r}", answer(client.get("/api/activity", params={"from": value})))
