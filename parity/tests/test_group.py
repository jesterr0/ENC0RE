"""Group settings and the variant profile (from backend/tests/test_group.py and
test_variant_profile.py)."""

import copy

import pytest

from conftest import answer, login, make_user
from test_labels_blocks import activity, as_user
from test_matching import LAYERED


@pytest.fixture
def people(db):
    return {name: make_user(db, name, role) for name, role in
            [("ann", "member"), ("boss", "manager"), ("root", "admin")]}


def test_group_settings(client, db, people, snapshot):
    with as_user(client, "ann") as ann:
        snapshot("member reads", answer(ann.get("/api/group")))
    with as_user(client, "boss") as boss:
        snapshot("manager edits", answer(boss.patch("/api/group", json={"name": "x"})))
    login(client, "root")
    snapshot("invalid", answer(client.patch("/api/group", json={
        "name": "", "scopes": [], "active_limit": 0, "existing_release_rule": "never",
        "lifetime_days": 4000, "reminder_days": "soon", "group_tags": ["", "x" * 65],
        "untagged": "maybe", "tolerance_hours": 200, "manual_completion_role": "member",
        "catalog_refresh_hours": 1.5, "require_two_factor": "all", "nav_hidden": ["forum", "home"],
    })))
    snapshot("more invalid", answer(client.patch("/api/group", json={
        "scopes": ["film"], "group_tags": ["a"] * 33, "tolerance_hours": "x", "active_limit": True, "catalog_refresh_hours": False, "lifetime_days": 2.5,
        "reminder_days": "4", "name": 5})))
    snapshot("not an object", answer(client.patch("/api/group", json=[1])))
    snapshot("empty", answer(client.patch("/api/group", content=b"")))
    snapshot("no change", answer(client.patch("/api/group", json={})))
    ann = people["ann"]
    db.execute("INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, expires_at)"
               " VALUES (%s, 'movie', 603, 'res=1080p', 'Movie', now() + interval '3 days')", (ann,))
    snapshot("edit", answer(client.patch("/api/group", json={
        "name": "  Encoders  ", "scopes": ["season", "movie", "season"], "active_limit": 5,
        "existing_release_rule": "block", "lifetime_days": 30, "reminder_days": 2,
        "group_tags": [" GRP ", "abc", " ", "Zed", "abc"], "untagged": "ignore",
        "tolerance_hours": 2.5, "manual_completion_role": "admin", "catalog_refresh_hours": 12,
        "require_two_factor": "off", "nav_hidden": ["tools", "forum", "forum"],
    })))
    snapshot("same again", answer(client.patch("/api/group", json={"tolerance_hours": 2.5, "name": "Encoders"})))
    snapshot("nulls", answer(client.patch("/api/group", json={
        "active_limit": None, "lifetime_days": None, "name": None, "scopes": None, "tolerance_hours": 0})))
    snapshot("deadline cleared", db.execute("SELECT expires_at IS NULL FROM claim").fetchone()[0])
    snapshot("two-factor for staff", answer(client.patch("/api/group", json={"require_two_factor": "managers"})))
    snapshot("two-factor unchanged", answer(client.get("/api/group"))[1]["require_two_factor"])
    snapshot("activity", activity(db))


def claim(db, member, key, tmdb_id=603, media_type="movie", season=None):
    return db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot)"
        " VALUES (%s, %s, %s, %s, %s, 'Title') RETURNING id", (member, media_type, tmdb_id, season, key),
    ).fetchone()[0]


def test_profile_changes(client, db, people, snapshot):
    ann = people["ann"]
    claim(db, ann, "res=1080p")
    claim(db, ann, "res=2160p", tmdb_id=604)
    claim(db, ann, "res=720p", tmdb_id=605)
    claim(db, ann, "res=1080p", tmdb_id=1399, media_type="tv", season=1)
    db.execute("INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot) VALUES ('movie', 603, 'res=1080p', 'Movie')")
    with as_user(client, "boss") as boss:
        snapshot("manager review", answer(boss.get("/api/variant-profile/review")))
        snapshot("manager preview", answer(boss.post("/api/variant-profile/preview", json=LAYERED)))
    login(client, "root")
    snapshot("preview", answer(client.post("/api/variant-profile/preview", json=LAYERED)))
    snapshot("version unchanged", db.execute("SELECT max(version) FROM variant_profile").fetchone()[0])
    snapshot("put", answer(client.put("/api/variant-profile", json=LAYERED)))
    snapshot("keys", [list(r) for r in db.execute("SELECT tmdb_id, variant_key, profile_version FROM claim ORDER BY id")])
    snapshot("release keys", [r[0] for r in db.execute("SELECT variant_key FROM release")])
    snapshot("review", answer(client.get("/api/variant-profile/review")))
    snapshot("group profile", answer(client.get("/api/group"))[1]["profile"])
    # Dropping dynamic range sends two claims onto one key: neither moves.
    flat = {"attributes": [LAYERED["attributes"][0]], "variants": [{"res": "2160p"}, {"res": "1080p"}]}
    claim(db, ann, "dr=dv|res=2160p", tmdb_id=606)
    claim(db, ann, "dr=hdr10|res=2160p", tmdb_id=606)
    snapshot("collision", answer(client.put("/api/variant-profile", json=flat)))
    snapshot("activity", activity(db))


def test_try_name(client, db, people, snapshot):
    login(client, "root")
    for name in ["Movie.2160p.DV.HDR10-GRP", "Movie.1080p-GRP", "Movie.Extended.2160p.HDR-GRP",
                 "Show.S01.720p-GRP", "Movie-GRP"]:
        snapshot(f"current {name}", answer(client.post("/api/variant-profile/try", json={"name": name})))
        snapshot(f"draft {name}", answer(client.post("/api/variant-profile/try",
                                                     json={"name": name, "definition": LAYERED})))
    snapshot("invalid", answer(client.post("/api/variant-profile/try", json={"name": "", "definition": {}})))
    snapshot("missing", answer(client.post("/api/variant-profile/try", json={"definition": None})))
    with as_user(client, "boss") as boss:
        snapshot("manager", answer(boss.post("/api/variant-profile/try", json={"name": "x"})))


def broken(change):
    profile = copy.deepcopy(LAYERED)
    change(profile)
    return profile


INVALID = {
    "empty": {},
    "list": [],
    "wrong types": {"attributes": "res", "variants": [1, {"res": 2}], "qualifiers": {}},
    "no attributes": {"attributes": [], "variants": []},
    "too many qualifiers": broken(lambda p: p.update(qualifiers=p["qualifiers"] * 5)),
    "fields": broken(lambda p: p["attributes"][0].update(key="Res!", label="", values=[{"label": 3}])),
    "value fields": broken(lambda p: p["attributes"][1]["values"][0].update(
        key="", aliases=["ok", 4], carries="x")),
    "nested model": broken(lambda p: p["attributes"].append(7)),
    "bad alias": broken(lambda p: p["attributes"][1]["values"][0].update(aliases=["  "])),
    "dup values": broken(lambda p: p["attributes"][0]["values"].append({"key": "1080p", "label": "Full HD"})),
    "clashing spelling": broken(lambda p: p["attributes"][1]["values"][1].update(aliases=["SDR"])),
    "carries other": broken(lambda p: p["attributes"][1]["values"][0].update(carries=["nope"])),
    "carries cycle": broken(lambda p: p["attributes"][1]["values"][1].update(carries=["dv"])),
    "bad default": broken(lambda p: p["attributes"][1].update(default="hlg")),
    "default type": broken(lambda p: p["attributes"][1].update(default=5)),
    "qualifier carries": broken(lambda p: p["qualifiers"][0]["values"][0].update(carries=["extended"])),
    "dup attribute": broken(lambda p: p["attributes"].append(p["attributes"][0])),
    "dup qualifier": broken(lambda p: p["qualifiers"].append(p["qualifiers"][0])),
    "both": broken(lambda p: p["qualifiers"].append({"key": "res", "label": "R", "values": [{"key": "a", "label": "A"}]})),
    "variant keys": broken(lambda p: p["variants"].append({"res": "2160p"})),
    "variant value": broken(lambda p: p["variants"].append({"dr": "hlg", "res": "2160p"})),
    "dup variant": broken(lambda p: p["variants"].append({"dr": "dv", "res": "2160p"})),
    "two bad attributes": broken(lambda p: [a.update(label="") for a in p["attributes"]]),
}


@pytest.mark.parametrize("case", INVALID)
def test_invalid_profiles(client, db, people, snapshot, case):
    login(client, "root")
    snapshot("put", answer(client.put("/api/variant-profile", json=INVALID[case])))
    snapshot("preview", answer(client.post("/api/variant-profile/preview", json=INVALID[case])))
    snapshot("try", answer(client.post("/api/variant-profile/try", json={"name": "x", "definition": INVALID[case]})))
