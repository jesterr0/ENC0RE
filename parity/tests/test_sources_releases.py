"""Release sources (manager API) and the members' releases list (from
backend/tests/test_ingest.py, test_releases.py, test_admin_roles.py)."""

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from conftest import answer, login, make_user, run_task, set_setting
from test_matching import LAYERED, use_profile  # noqa: F401  (fixture)

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}


def created(r):
    """A created source without its token, which differs per run."""
    status, body = answer(r)
    token = body.pop("token", None)
    assert token is None or token.startswith("cs_") and len(token) > 40
    return [status, body]


def activity(db):
    return [list(r) for r in db.execute(
        "SELECT actor_name, action, target_type, target_label, details FROM activity_entry ORDER BY id")]


# ---------------------------------------------------------------- sources


def test_sources_need_staff_and_writes_need_an_admin(client, db, snapshot):
    snapshot("anon", [client.get("/api/sources").status_code])
    make_user(db, "bob")
    login(client, "bob")
    r = client.get("/api/sources")
    snapshot("member", answer(r))
    with client.browser(same_address=False) as boss:
        make_user(db, "boss", "manager")
        login(boss, "boss")
        assert boss.get("/api/sources").status_code == 200
        for method, path, body in [
            ("POST", "/api/sources", {"name": "x", "label": "X"}),
            ("PATCH", "/api/sources/1", {"mode": "trusted"}),
            ("POST", "/api/sources/1/rotate-token", None),
        ]:
            r = boss.request(method, path, json=body)
            snapshot(f"manager {method} {path}", answer(r))


def test_create_list_and_validate(client, db, snapshot):
    make_user(db, "root", "admin")
    login(client, "root")
    r = client.post("/api/sources", json={"name": "archive", "label": "  Archive  ", "mode": "observe"})
    snapshot("observe", created(r))
    r = client.post("/api/sources", json={"name": "mirror", "label": "Mirror"})
    snapshot("default mode", created(r))
    r = client.post("/api/sources", json={"name": "mirror", "label": "Again"})
    snapshot("duplicate", answer(r))
    for label, body in {
        "bad name": {"name": "-Bad_Name", "label": "X"},
        "long name": {"name": "a" * 33, "label": "X"},
        "empty label": {"name": "ok", "label": ""},
        "long label": {"name": "ok", "label": "x" * 81},
        "bad mode": {"name": "ok", "label": "X", "mode": "nope"},
        "missing": {"label": "X"},
        "everything": {"name": "", "label": "", "mode": ""},
    }.items():
        r = client.post("/api/sources", json=body)
        snapshot(label, answer(r))
    r = client.get("/api/sources")
    snapshot("list", answer(r))
    snapshot("activity", activity(db))
    stored = db.execute("SELECT token_hash FROM release_source").fetchall()
    assert all(len(h) == 64 for (h,) in stored)


def test_edit_and_rotate(client, db, snapshot):
    make_user(db, "root", "admin")
    login(client, "root")
    r = client.post("/api/sources", json={"name": "tracker", "label": "Tracker", "mode": "review"})
    source_id, token = r.json()["id"], r.json()["token"]
    bearer = {"Authorization": f"Bearer {token}"}
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title) VALUES ('tv', 1399, 'Show')")
    db.execute("INSERT INTO catalog_season (series_id, season_number) VALUES (1399, 1)")
    set_setting(db, "matching.group_tags", ["GRP"])
    r = client.post("/api/ingest/v1/sightings", headers=bearer, json={"contract": "1.0", "sightings": [
        {"source_item_id": "1", "raw_name": "Show.S01.2160p.WEB-DL-GRP", "published_at": T0.isoformat(),
         "external_ids": SHOW},
        {"source_item_id": "2", "raw_name": "Show.S01.WEB-DL-GRP", "published_at": T0.isoformat(),
         "external_ids": SHOW}]})
    assert r.status_code == 200, r.text
    run_task("release-matching")
    snapshot("counts", client.get("/api/sources").json())

    for label, body in {
        "nothing": {},
        "nulls": {"label": None, "mode": None, "enabled": None},
        "label": {"label": " Renamed "},
        "same": {"label": "Renamed"},
        "bad": {"mode": "nope", "label": ""},
        "observe": {"mode": "observe", "enabled": False},
        "back": {"mode": "review", "enabled": True},
    }.items():
        r = client.patch(f"/api/sources/{source_id}", json=body)
        snapshot(f"patch {label}", answer(r))
    # Leaving review mode sent the sighting waiting for confirmation back to matching.
    snapshot("sightings", [list(r) for r in db.execute(
        "SELECT source_item_id, match_status, match_reason FROM sighting ORDER BY source_item_id")])
    r = client.patch("/api/sources/999999", json={"label": "x"})
    snapshot("missing", answer(r))
    r = client.patch("/api/sources/abc", json={})
    snapshot("bad id", answer(r))
    # Path errors name the parameter, also among several.
    for path in ["/api/titles/movie/abc/history", "/api/members/1/tokens/x", "/api/members/x/tokens/1"]:
        r = client.request("DELETE" if "tokens" in path else "GET", path)
        snapshot(f"bad {path}", answer(r))

    r = client.post(f"/api/sources/{source_id}/rotate-token")
    snapshot("rotated", created(r))
    new = r.json()["token"]
    assert client.get("/api/ingest/v1/source", headers=bearer).status_code == 401
    assert client.get("/api/ingest/v1/source", headers={"Authorization": f"Bearer {new}"}).status_code == 200
    r = client.post("/api/sources/999999/rotate-token")
    snapshot("rotate missing", answer(r))
    snapshot("activity", activity(db))


# ---------------------------------------------------------------- the releases list


TOKENS = {"tracker": ("trusted", "cs_tracker"), "archive": ("observe", "cs_archive"),
          "mirror": ("review", "cs_mirror")}


@pytest.fixture
def releases(db):
    """Three releases: one seen on tracker and archive, one only on archive, a movie on tracker."""
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title, poster_path) VALUES"
        " ('tv', 1399, 'Show', '/s.jpg'), ('movie', 603, 'The Matrix', '/m.jpg')")
    db.execute("INSERT INTO catalog_season (series_id, season_number) VALUES (1399, 1), (1399, 2)")
    for name, (mode, token) in TOKENS.items():
        db.execute("INSERT INTO release_source (name, label, mode, token_hash) VALUES (%s, %s, %s, %s)",
                   (name, name.title(), mode, hashlib.sha256(token.encode()).hexdigest()))
    set_setting(db, "matching.group_tags", ["GRP"])
    return db


def sight(client, source, *items):
    body = {"contract": "1.0", "sightings": [
        {"source_item_id": item, "raw_name": name, "external_ids": ids,
         "published_at": (T0 + timedelta(hours=hours)).isoformat(),
         "url": f"https://{source}.example/t/{item}"}
        for item, name, ids, hours in items]}
    r = client.post("/api/ingest/v1/sightings", headers={"Authorization": f"Bearer {TOKENS[source][1]}"}, json=body)
    assert r.status_code == 200, r.text


def standard(client):
    both = "Show.S01.2160p.WEB-DL.DV-GRP"
    sight(client, "tracker", ("1", both, SHOW, 24), ("2", "The.Matrix.1999.2160p.UHD.BluRay-GRP", MOVIE, 72))
    sight(client, "archive", ("a1", both.replace(".", " "), SHOW, 25),
          ("a2", "Show.S02.2160p.WEB-DL-GRP", SHOW, 48))
    # Waits for confirmation: not a release, not "seen on" the mirror.
    sight(client, "mirror", ("m1", "Show.S02.2160p.WEB-DL-GRP", SHOW, 49))
    run_task("release-matching")


def test_releases_list_and_filters(client, releases, snapshot):
    assert client.get("/api/releases").status_code == 401
    standard(client)
    make_user(releases, "bob")
    login(client, "bob")
    for label, params in {
        "all": {},
        "tracker": {"seen_on": "tracker"},
        "archive not tracker": {"seen_on": "archive", "not_seen_on": "tracker"},
        "mirror": {"seen_on": "mirror"},
        "not mirror": {"not_seen_on": "mirror"},
        "nope": {"seen_on": "nope"},
        "movies": {"media_type": "movie"},
        "1080p": {"variant_key": "res=1080p"},
        "2160p": {"variant_key": "res=2160p"},
        "title": {"q": "matrix"},
        "name": {"q": " dv-grp "},
        "like chars": {"q": "100%_"},
        "blank": {"q": "  ", "media_type": "", "seen_on": ""},
        "page size": {"not_seen_on": "archive", "page_size": 1},
        "page 2": {"page": 2, "page_size": 2},
        "past the end": {"page": 9},
    }.items():
        r = client.get("/api/releases", params=params)
        snapshot(label, answer(r))

    # A dismissed sighting is not a badge.
    releases.execute("UPDATE sighting SET match_status = 'dismissed' WHERE source_item_id = 'a1'")
    r = client.get("/api/releases", params={"seen_on": "archive"})
    snapshot("dismissed", answer(r))
    # A withdrawn sighting shows as withdrawn while another source keeps the release.
    releases.execute("UPDATE sighting SET match_status = 'matched', withdrawn_at = now() WHERE source_item_id = 'a1'")
    r = client.get("/api/releases", params={"q": "show.s01"})
    snapshot("withdrawn", answer(r))


def test_releases_validation(client, releases, snapshot):
    make_user(releases, "bob")
    login(client, "bob")
    for label, params in {
        "q": {"q": "x" * 101},
        "media type": {"media_type": "book"},
        "variant": {"variant_key": "x" * 256},
        "seen on": {"seen_on": "x" * 33, "not_seen_on": "y" * 33},
        "qualifiers": {"qualifier": [f"cut={i}" for i in range(9)]},
        "page": {"page": 0, "page_size": 101},
        "not ints": {"page": "x", "page_size": "1.5"},
        "everything": {"q": "x" * 101, "media_type": "x", "page": "-1"},
    }.items():
        r = client.get("/api/releases", params=params)
        snapshot(label, answer(r))


def test_releases_with_qualifiers(client, releases, snapshot, use_profile):
    use_profile(LAYERED)
    sight(client, "tracker",
          ("1", "Movie.1999.1080p.Extended-GRP", MOVIE, 1),
          ("2", "Movie.1999.1080p-GRP", MOVIE, 2),
          ("3", "Movie.1999.2160p.DV-GRP", MOVIE, 3),
          ("4", "Movie.1999.1080p.Theatrical-GRP", MOVIE, 4))
    run_task("release-matching")
    make_user(releases, "bob")
    login(client, "bob")
    for label, params in {
        "all": {},
        "base": {"variant_key": "dr=sdr|res=1080p"},
        "extended": {"qualifier": "cut=extended"},
        "no cut": {"variant_key": "dr=sdr|res=1080p", "qualifier": "cut="},
        "two": {"qualifier": ["cut=extended", "cut=theatrical"]},
        "unknown key": {"qualifier": "nope="},
    }.items():
        r = client.get("/api/releases", params=params)
        snapshot(label, answer(r))
