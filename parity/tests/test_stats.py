"""Group stats (from backend/tests/test_stats.py): months, members, points
and range refusals."""

from datetime import UTC, datetime

import pytest

from conftest import answer, login, make_user, set_setting


@pytest.fixture
def data(db):
    ids = {name: make_user(db, name, role) for name, role in
           [("ann", "member"), ("Bob", "member"), ("boss", "manager"), ("zed", "member"), ("old", "member")]}
    db.execute("UPDATE app_user SET is_active = false WHERE username = 'old'")
    db.execute(
        "INSERT INTO catalog_season (series_id, season_number, name, episode_count)"
        " VALUES (10, 1, 'S1', 8), (10, 2, 'S2', NULL), (11, 1, 'S1', 12)"
    )
    claims = [
        # member, media, tmdb, season, closed_at, state
        ("ann", "movie", 1, None, "2026-01-15T10:00:00Z", "completed"),
        ("ann", "movie", 2, None, "2026-01-31T23:59:59Z", "completed"),
        ("ann", "tv", 10, 1, "2026-02-01T00:00:00Z", "completed"),
        ("Bob", "tv", 10, 2, "2026-02-10T00:00:00Z", "completed"),
        ("Bob", "tv", 11, 1, "2026-03-05T00:00:00Z", "completed"),
        ("boss", "movie", 3, None, "2025-12-31T23:00:00Z", "completed"),
        ("old", "movie", 4, None, "2026-02-20T00:00:00Z", "completed"),
        ("zed", "movie", 5, None, None, "active"),
        ("zed", "movie", 6, None, "2026-02-01T00:00:00Z", "canceled"),
    ]
    claim_ids = {}
    for member, media, tmdb, season, closed, state in claims:
        claim_ids[(media, tmdb, season)] = db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, state,"
            " closed_at, completion_mode) VALUES (%s, %s, %s, %s, 'res=1080p', 'x', %s, %s, %s) RETURNING id",
            (ids[member], media, tmdb, season, state, closed, "manual" if state == "completed" else None),
        ).fetchone()[0]
    # The season's episodes at completion win over the catalog's count.
    db.execute(
        "INSERT INTO contribution_entry (member_id, kind, claim_id, points, episodes, earned_at)"
        " VALUES (%s, 'claim', %s, 10.25, 6, '2026-02-01T00:00:00Z'), (%s, 'claim', %s, NULL, NULL, '2026-02-10T00:00:00Z')",
        (ids["ann"], claim_ids[("tv", 10, 1)], ids["Bob"], claim_ids[("tv", 10, 2)]),
    )
    db.execute(
        "INSERT INTO contribution_entry (member_id, kind, points, earned_at, category)"
        " VALUES (%s, 'adjustment', 2.5, '2025-06-01T00:00:00Z', 'bonus'), (%s, 'adjustment', -1, '2026-03-01T00:00:00Z', NULL)",
        (ids["ann"], ids["Bob"]),
    )
    source = db.execute(
        "INSERT INTO release_source (name, label, token_hash) VALUES ('trk', 'Tracker', 'x') RETURNING id"
    ).fetchone()[0]
    for n, (published, first_seen, withdrawn) in enumerate([
        ("2026-01-02T00:00:00Z", "2026-03-01T00:00:00Z", None),
        (None, "2026-02-14T00:00:00Z", None),
        ("2026-02-28T23:59:59Z", "2026-02-28T23:59:59Z", None),
        ("2026-02-05T00:00:00Z", "2026-02-05T00:00:00Z", [True]),
        ("2026-02-06T00:00:00Z", "2026-02-06T00:00:00Z", [True, False]),
        ("2024-07-01T00:00:00Z", "2024-07-01T00:00:00Z", None),
    ]):
        rid = db.execute(
            "INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot, published_at, first_seen_at)"
            " VALUES ('movie', %s, 'res=1080p', 'x', %s, %s) RETURNING id",
            (100 + n, published, first_seen),
        ).fetchone()[0]
        for k, gone in enumerate(withdrawn or []):
            db.execute(
                "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at, release_id, withdrawn_at,"
                " match_status) VALUES (%s, %s, 'x', now(), %s, %s, 'matched')",
                (source, f"s{rid}-{k}", rid, datetime.now(UTC) if gone else None),
            )
    return ids


def test_ranges(client, data, snapshot):
    login(client, "ann")
    for label, params in {
        "quarter": {"from": "2026-01", "to": "2026-03"},
        "one month": {"from": "2026-02", "to": "2026-02"},
        "to only": {"to": "2026-02"},
        "long": {"from": "2024-01", "to": "2026-12"},
        "python ints": {"from": "+026-01", "to": "2026-0_"},
        "spaces": {"from": " 2026-1", "to": "2026-03"},
        "empty from": {"from": "", "to": "2026-01"},
    }.items():
        snapshot(label, answer(client.get("/api/stats", params=params)))


def test_points_need_the_module(client, data, snapshot):
    login(client, "boss")
    snapshot("module off", answer(client.get("/api/stats", params={"from": "2026-01", "to": "2026-03"})))


def test_points(client, db, data, snapshot):
    set_setting(db, "contribution.enabled", True)
    params = {"from": "2026-01", "to": "2026-03"}
    login(client, "boss")
    snapshot("manager", answer(client.get("/api/stats", params=params)))
    with client.browser(same_address=False) as ann:
        login(ann, "ann")
        snapshot("member", answer(ann.get("/api/stats", params=params)))


def test_default_range(client, data, db, snapshot):
    # The default range is the last 12 months: move the data, which is laid out
    # for January to December 2026, so that December is this month.
    today = datetime.now(UTC)
    months = (today.year - 2026) * 12 + today.month - 12
    for table, column in [("claim", "closed_at"), ("release", "published_at"), ("release", "first_seen_at")]:
        db.execute(
            f"UPDATE {table} SET {column} = ({column} AT TIME ZONE 'UTC' + %s * interval '1 month') AT TIME ZONE 'UTC'",
            (months,),
        )
    db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, state, closed_at,"
        " completion_mode) VALUES (%s, 'movie', 77, 'res=1080p', 'x', 'completed', now(), 'manual')",
        (data["zed"],),
    )
    login(client, "ann")
    body = client.get("/api/stats").json()
    now = datetime.now(UTC)
    assert body["end"] == f"{now.year:04d}-{now.month:02d}"
    assert len(body["months"]) == 12 and body["months"][-1]["month"] == body["end"]
    assert body["months"][0]["month"] == body["start"]
    snapshot("members", body["members"])
    snapshot("totals", body["totals"])


def test_refusals(client, data, snapshot):
    assert client.get("/api/stats").status_code == 401
    login(client, "ann")
    for label, params in {
        "reversed": {"from": "2026-03", "to": "2026-01"},
        "too long": {"from": "1900-01", "to": "2026-12"},
        "max": {"from": "1977-01", "to": "2026-12"},
        "bad from": {"from": "2026-13"},
        "bad to": {"to": "26-01"},
        "both bad": {"from": "x", "to": "y"},
        "year zero": {"from": "0000-01"},
        "three parts": {"from": "20-6-01"},
        "quote": {"from": "2026'01"},
        "over length": {"from": "2026-001", "to": "2026-0001"},
        "letters": {"from": "abcd-ef"},
    }.items():
        snapshot(label, answer(client.get("/api/stats", params=params)))
