"""Request matching: tracker requests posted through the ingest API and the
worker's request-matching task, which matches them, marks the ones a release
covers and announces new ones (from backend/tests/test_request_matching.py).

Releases come from sightings matched by the release-matching task. Each test
reads back what the tasks wrote (requests, their marks, outbox events) and
compares it with the Python core's through snapshots."""

import hashlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from conftest import run_task, set_setting

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}
TOKEN = "cs_requests"
LAYERED = {
    "attributes": [
        {"key": "res", "label": "Resolution", "values": [
            {"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}]},
        {"key": "dr", "label": "Dynamic range", "default": "sdr", "values": [
            {"key": "sdr", "label": "SDR"},
            {"key": "hdr10", "label": "HDR10", "aliases": ["HDR"]},
            {"key": "dv", "label": "Dolby Vision", "aliases": ["DV"], "carries": ["hdr10"]}]},
    ],
    "variants": [{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}, {"res": "1080p", "dr": "sdr"}],
}


@pytest.fixture
def world(db):
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title, imdb_id) VALUES"
        " ('tv', 1399, 'Show', 'tt0944947'), ('movie', 603, 'Movie', 'tt0133093')"
    )
    db.execute("INSERT INTO catalog_season (series_id, season_number) VALUES (1399, 1), (1399, 2)")
    db.execute(
        "INSERT INTO release_source (name, label, mode, token_hash) VALUES ('tracker', 'Tracker', 'trusted', %s)",
        (hashlib.sha256(TOKEN.encode()).hexdigest(),),
    )
    set_setting(db, "matching.group_tags", ["GRP"])
    return db


@pytest.fixture
def use_profile(db):
    """variant_profile is kept between tests: the added version is removed afterwards."""
    first = db.execute("SELECT max(version) FROM variant_profile").fetchone()[0]

    def use(definition):
        db.execute("INSERT INTO variant_profile (version, definition)"
                   " SELECT max(version) + 1, %s::jsonb FROM variant_profile", (json.dumps(definition),))

    yield use
    db.execute("DELETE FROM variant_profile WHERE version > %s", (first,))


AUTH = {"Authorization": f"Bearer {TOKEN}"}


def ask(client, *items, when=T0):
    """Post requests: (item, name, ids, hours, extra fields)."""
    body = {"contract": "1.0", "requests": [
        {"source_item_id": item, "name": name, "external_ids": ids,
         "requested_at": (when + timedelta(hours=hours)).isoformat(), **extra}
        for item, name, ids, hours, extra in items
    ]}
    r = client.post("/api/ingest/v1/requests", headers=AUTH, json=body)
    assert r.status_code == 200, r.text


def q(item, name, ids=MOVIE, hours=0, **extra):
    return (item, name, ids, hours, extra)


def sight(client, *items, when=T0):
    """Post sightings: (item, name, ids, hours)."""
    body = {"contract": "1.0", "sightings": [
        {"source_item_id": item, "raw_name": name, "external_ids": ids,
         "published_at": (when + timedelta(hours=hours)).isoformat()}
        for item, name, ids, hours in items
    ]}
    r = client.post("/api/ingest/v1/sightings", headers=AUTH, json=body)
    assert r.status_code == 200, r.text


def withdraw(client, *items):
    r = client.post("/api/ingest/v1/withdrawals", headers=AUTH,
                    json={"contract": "1.0", "source_item_ids": list(items), "force": True})
    assert r.status_code == 200, r.text


def outcome(db):
    requests = [list(r) for r in db.execute(
        "SELECT q.source_item_id, q.status, q.match_status, q.match_reason, q.match_detail, q.parsed,"
        " q.media_type, q.tmdb_id, q.season_number, q.episode_number, q.variant_key,"
        " q.matched_at IS NOT NULL, r.name_key, q.fulfilled_at IS NOT NULL,"
        " q.opened_announced_at IS NOT NULL, q.attempts, q.last_error"
        " FROM tracker_request q LEFT JOIN release r ON r.id = q.fulfilled_release_id ORDER BY q.source_item_id")]
    outbox = [p for (p,) in db.execute(
        "SELECT payload - 'event_id' FROM outbox_event ORDER BY payload->>'type',"
        " payload->'request'->>'name', created_at")]
    return {"requests": requests, "outbox": outbox}


def snap(snapshot, db, label="outcome"):
    for key, value in outcome(db).items():
        snapshot(f"{label} {key}", json.loads(json.dumps(value, default=str)))


# ---------------------------------------------------------------- matching


def test_decision_table(client, world, snapshot):
    ask(client,
        q("variant", "Movie 1999 2160p"),
        q("whole", "Movie 1999"),
        q("several", "Movie 1999", evidence={"resolution": ["1080p", "2160p"]}),
        q("evidence", "Movie 1999", evidence={"resolution": "1080p"}),
        q("imdb", "Movie 1999 1080p", {"imdb": "tt0133093"}),
        q("season", "Show S02 2160p", SHOW),
        q("episode", "Show S01E05 1080p", SHOW),
        q("no ids", "Movie 1999", {}),
        q("tvdb", "Movie 1999", {"tvdb": 12}),
        q("unknown", "Movie 1999", {"imdb": "tt9999999"}),
        q("conflict", "Movie 1999", {**MOVIE, "imdb": "tt0944947"}),
        q("multi", "Show S01-S02 2160p", SHOW),
        q("no scope", "Show 2160p", SHOW),
        q("movie season", "Movie S01 1080p"),
        q("not claimable", "Movie 1999 720p"),
        q("filled", "Movie 1999 2160p", status="filled"),
        q("pending", "Movie 1999 2160p", status="pending"),
    )
    run_task("request-matching")
    snap(snapshot, world)

    # The group tag isn't needed; a disabled scope sends to review.
    set_setting(world, "matching.group_tags", [])
    set_setting(world, "claims.scopes", ["movie"])
    world.execute("UPDATE tracker_request SET match_status = 'pending'")
    run_task("request-matching")
    snap(snapshot, world, "settings")


def test_a_manager_set_title(client, world, snapshot):
    ask(client,
        q("set", "Some other name 2160p", {}),
        q("season", "Show 2160p", MOVIE),
        q("missing", "Movie", {}),
        q("empty", "Movie 1999 1080p"))
    for item, title in [("set", {"media_type": "movie", "tmdb_id": 603}),
                        ("season", {"media_type": "tv", "tmdb_id": 1399, "season_number": 2}),
                        ("missing", {"media_type": "movie", "tmdb_id": 999999}),
                        ("empty", {})]:
        world.execute("UPDATE tracker_request SET title_set = %s::jsonb WHERE source_item_id = %s",
                      (json.dumps(title), item))
    run_task("request-matching")
    snap(snapshot, world)


def test_layered_profile(client, world, snapshot, use_profile):
    use_profile(LAYERED)
    ask(client,
        q("both", "Movie 1999 2160p", evidence={"dynamic_range": ["dv", "hdr10"]}),
        q("dv", "Movie 1999 2160p DV"),
        q("hdr", "Movie 1999 2160p HDR"),
        q("sdr", "Movie 1999 2160p"),
        q("plain", "Movie 1999 1080p"))
    run_task("request-matching")
    snap(snapshot, world)


# ---------------------------------------------------------------- fulfilment


def test_fulfilment(client, world, snapshot):
    set_setting(world, "matching.tolerance_hours", 6)
    ask(client,
        q("later", "Movie 1999 2160p"),
        q("whole", "Movie 1999", hours=1),
        q("other variant", "Movie 1999 1080p"),
        q("too late", "Movie 1999 2160p", hours=48),
        q("tolerance", "Movie 1999 2160p", hours=26),
        q("s1", "Show S01 2160p", SHOW),
        q("s2", "Show S02 2160p", SHOW),
        q("episode", "Show S01E03 2160p", SHOW),
        q("filled", "Movie 1999 2160p", status="filled"),
        q("unresolved", "Movie 1999 2160p", {}),
        q("withdrawn", "Movie 1999 2160p"))
    r = client.post("/api/ingest/v1/request-withdrawals", headers=AUTH,
                    json={"contract": "1.0", "source_item_ids": ["withdrawn"]})
    assert r.status_code == 200, r.text
    run_task("request-matching")
    snap(snapshot, world, "matched")

    sight(client, ("first", "Movie.1999.2160p.WEB-DL-GRP", MOVIE, 30),
          ("pack", "Show.S01.2160p.WEB-DL-GRP", SHOW, 30))
    run_task("release-matching")
    run_task("request-matching")
    snap(snapshot, world, "first")

    # A second release changes nothing: the first stays recorded.
    sight(client, ("repack", "Movie.1999.2160p.REPACK.WEB-DL-GRP", MOVIE, 60))
    run_task("release-matching")
    run_task("request-matching")
    snap(snapshot, world, "repack")

    # The first is withdrawn: its marks move to the next release that fits.
    withdraw(client, "first")
    run_task("release-matching")
    run_task("request-matching")
    snap(snapshot, world, "withdrawn")

    # A request renamed to another variant loses its mark.
    ask(client, q("later", "Movie 1999 1080p"))
    run_task("request-matching")
    snap(snapshot, world, "renamed")


# ---------------------------------------------------------------- announcing


def test_announcements(client, world, snapshot):
    now = datetime.now(UTC)
    ask(client,
        q("matched", "Movie 1999 2160p", hours=-1, url="https://t.example/1", claimed_on_tracker=True,
          reward={"amount": 2.5, "unit": "BP"}),
        q("season", "Show S01E02 1080p", SHOW, hours=-2, reward={"amount": 3, "unit": "GB"}),
        q("unresolved", "Something", {}, hours=-3),
        q("old", "Movie 1999 1080p", hours=-24 * 4),
        q("filled", "Movie 1999", hours=-1, status="filled"),
        q("covered", "Show S02 2160p", SHOW, hours=-5),
        when=now)
    sight(client, ("rel", "Show.S02.2160p.WEB-DL-GRP", SHOW, -1), when=now)
    run_task("release-matching")
    # Matched and marked first; announced in the same pass.
    run_task("request-matching")
    snap(snapshot, world, "first")

    # Another pass sends nothing again.
    run_task("request-matching")
    snap(snapshot, world, "again")

    # Reopened on the tracker: announced once more.
    ask(client, q("filled", "Movie 1999", hours=-1), when=now)
    run_task("request-matching")
    snap(snapshot, world, "reopened")
