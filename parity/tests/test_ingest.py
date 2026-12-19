"""The release source API: tokens, sightings, withdrawals, live items,
requests and status reports (from backend/tests/test_ingest.py,
test_withdrawals.py, test_request_ingest.py, test_extension_status.py).

Payload validation is covered case by case by the Rust core's golden test
(core/tests/fixtures/ingest_golden.json); these tests cover the HTTP and
database side."""

import hashlib
import json

import pytest

from conftest import eventually, make_user

TOKEN = "cs_parity-token"
OTHER_TOKEN = "cs_other-token"


def sighting(item_id: str, **extra) -> dict:
    return {
        "source_item_id": item_id,
        "raw_name": f"Movie.2020.1080p.BluRay-GRP.{item_id}",
        "published_at": "2026-01-02T03:04:05.5+02:00",
        **extra,
    }


def make_source(db, name="tracker", token=TOKEN, mode="review", enabled=True) -> int:
    return db.execute(
        "INSERT INTO release_source (name, label, mode, enabled, token_hash)"
        " VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (name, name.title() + " Tracker", mode, enabled, hashlib.sha256(token.encode()).hexdigest()),
    ).fetchone()[0]


def auth(token=TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def source(db) -> int:
    return make_source(db)


def rows(db, table="sighting", columns="source_item_id, raw_name, published_at, url, evidence,"
         " external_ids, match_status, match_reason, withdrawn_at IS NOT NULL AS withdrawn"):
    cur = db.execute(f"SELECT {columns} FROM {table} ORDER BY source_item_id")
    names = [d.name for d in cur.description]
    return [
        {k: v.isoformat() if hasattr(v, "isoformat") else (str(v) if k.startswith("reward") and v is not None else v)
         for k, v in zip(names, row)}
        for row in cur.fetchall()
    ]


# ---------------------------------------------------------------- tokens


def test_token_is_required(client, source, snapshot):
    for label, headers in {
        "none": {},
        "basic": {"Authorization": f"Basic {TOKEN}"},
        "unknown": auth("cs_nope"),
        "empty": {"Authorization": "Bearer"},
    }.items():
        r = client.get("/api/ingest/v1/source", headers=headers)
        snapshot(label, [r.status_code, r.json()])
        r = client.post("/api/ingest/v1/sightings", headers=headers, content=b"not json")
        snapshot(label + " post", [r.status_code, r.json()])


def test_who_am_i(client, db, snapshot):
    make_source(db, mode="trusted")
    make_source(db, name="other", token=OTHER_TOKEN, mode="observe", enabled=False)
    db.execute("UPDATE release_source SET checkpoint = 'cp-9' WHERE name = 'other'")
    for token in (TOKEN, OTHER_TOKEN):
        r = client.get("/api/ingest/v1/source", headers=auth(token))
        snapshot(token, [r.status_code, r.json()])
    r = client.get("/api/ingest/v1/source", headers={"Authorization": f"bearer   {TOKEN}"})
    snapshot("loose header", [r.status_code, r.json()])


def test_a_disabled_source_is_refused(client, db, snapshot):
    make_source(db, enabled=False)
    for path, body in {
        "sightings": {"contract": "1.0", "sightings": [sighting("a")]},
        "withdrawals": {"contract": "1.0", "source_item_ids": ["a"]},
        "requests": {"contract": "1.0", "requests": []},
        "request-withdrawals": {"contract": "1.0", "source_item_ids": ["a"]},
    }.items():
        r = client.post(f"/api/ingest/v1/{path}", headers=auth(), json=body)
        snapshot(path, [r.status_code, r.json()])
    # A status report still works: a disabled extension may say why.
    r = client.post("/api/ingest/v1/status", headers=auth(), json={"key": "k", "label": "L", "state": "ok"})
    snapshot("status", [r.status_code, r.json()])


# ---------------------------------------------------------------- sightings


def test_sightings_are_stored_and_replayed(client, db, source, snapshot):
    batch = {
        "contract": "1.0",
        "checkpoint": "cp-1",
        "sightings": [
            sighting("a1", url="https://t.example/a1",
                     evidence={"group": "GRP", "resolution": "1080P", "attributes": {"src": ["web", "BluRay"]}},
                     external_ids={"tmdb": {"media_type": "movie", "id": 5}, "imdb": "tt01"}),
            sighting("a2"),
        ],
    }
    r = client.post("/api/ingest/v1/sightings", headers=auth(), json=batch)
    snapshot("first", [r.status_code, r.json()])
    assert eventually(lambda: len(rows(db)) == 2)
    snapshot("rows", rows(db))
    snapshot("source", db.execute(
        "SELECT checkpoint, last_batch_size, last_batch_at IS NOT NULL FROM release_source").fetchone())

    # The same batch again changes nothing; no checkpoint keeps the old one.
    del batch["checkpoint"]
    r = client.post("/api/ingest/v1/sightings", headers=auth(), json=batch)
    snapshot("replay", [r.status_code, r.json()])

    # A changed one is queued again; a completed one stays completed.
    db.execute("UPDATE sighting SET match_status = 'matched', match_reason = 'matched',"
               " confirmed_at = now() WHERE source_item_id = 'a1'")
    db.execute("UPDATE sighting SET match_status = 'matched', match_reason = 'completed',"
               " confirmed_at = now() WHERE source_item_id = 'a2'")
    batch["sightings"][0]["raw_name"] = "Changed.Name-GRP"
    batch["sightings"][1]["raw_name"] = "Changed.Too-GRP"
    batch["sightings"].append(sighting("a3"))
    batch["checkpoint"] = "cp-2"
    r = client.post("/api/ingest/v1/sightings", headers=auth(), json=batch)
    snapshot("changed", [r.status_code, r.json()])
    assert eventually(lambda: len(rows(db)) == 3)
    snapshot("changed rows", rows(db, columns="source_item_id, raw_name, match_status, match_reason,"
                                    " confirmed_at IS NOT NULL AS confirmed"))


def test_bad_bodies(client, source, snapshot):
    for label, content in {
        "not json": b"{nope",
        "empty": b"",
        "array": b"[]",
        "bad utf8": b"\xff\xfe",
        "invalid": json.dumps({"contract": "1.0", "sightings": [sighting(""), {"raw_name": 5}]}).encode(),
        "duplicate": json.dumps({"contract": "1.0", "sightings": [sighting("a"), sighting("a")]}).encode(),
        "contract": json.dumps({"contract": "9.9", "sightings": [sighting("a")]}).encode(),
    }.items():
        r = client.post("/api/ingest/v1/sightings", headers=auth(), content=content)
        snapshot(label, [r.status_code, r.json()])
    big = b'{"contract": "1.0", "sightings": ["' + b"x" * (2 * 1024 * 1024) + b'"]}'
    r = client.post("/api/ingest/v1/sightings", headers=auth(), content=big)
    snapshot("too large", [r.status_code, r.json()])


def test_sources_are_kept_apart(client, db, source):
    make_source(db, name="other", token=OTHER_TOKEN)
    body = {"contract": "1.0", "sightings": [sighting("same")]}
    assert client.post("/api/ingest/v1/sightings", headers=auth(), json=body).json()["created"] == 1
    assert client.post("/api/ingest/v1/sightings", headers=auth(OTHER_TOKEN), json=body).json()["created"] == 1
    assert eventually(lambda: len(rows(db)) == 2)


# ---------------------------------------------------------------- withdrawals


def post_sightings(client, ids, token=TOKEN):
    r = client.post("/api/ingest/v1/sightings", headers=auth(token),
                    json={"contract": "1.0", "sightings": [sighting(i) for i in ids]})
    assert r.status_code == 200, r.text


def test_withdrawals(client, db, source, snapshot):
    post_sightings(client, [f"s{i}" for i in range(10)])
    assert eventually(lambda: len(rows(db)) == 10)
    db.execute("UPDATE sighting SET match_status = 'unresolved', match_reason = 'no_title',"
               " match_detail = 'x' WHERE source_item_id = 's1'")
    db.execute("UPDATE sighting SET match_status = 'matched', match_reason = 'matched'"
               " WHERE source_item_id = 's2'")
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": ["s0", "s1", "s0", "nope"]})
    snapshot("first", [r.status_code, r.json()])
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": ["s0", "s2"]})
    snapshot("again", [r.status_code, r.json()])
    assert eventually(lambda: sum(x["withdrawn"] for x in rows(db)) == 3)
    snapshot("rows", rows(db, columns="source_item_id, match_status, match_reason, match_detail,"
                             " withdrawn_at IS NOT NULL AS withdrawn"))

    # 7 live: withdrawing 3 of them is 30% or more.
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": ["s3", "s4", "s5"]})
    snapshot("mass", [r.status_code, r.json()])
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": ["s3", "s4"]})
    snapshot("under the limit", [r.status_code, r.json()])
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": ["s5", "s6", "s7"], "force": True})
    snapshot("forced", [r.status_code, r.json()])

    # Sent again: restored and queued for matching.
    post_sightings(client, ["s0"])
    assert eventually(lambda: not next(x for x in rows(db) if x["source_item_id"] == "s0")["withdrawn"])
    snapshot("restored", [x for x in rows(db) if x["source_item_id"] == "s0"])
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(), json={"contract": "1.0", "source_item_ids": []})
    snapshot("invalid", [r.status_code, r.json()])


def test_withdrawing_a_completed_release_notes_the_claim(client, db, source, snapshot):
    make_source(db, name="other", token=OTHER_TOKEN, mode="trusted")
    post_sightings(client, [f"s{i}" for i in range(5)])
    post_sightings(client, ["o1"], token=OTHER_TOKEN)
    member = make_user(db, "alice")
    assert eventually(lambda: len(rows(db)) == 6)
    releases = []
    for name in ("Gone.Release-GRP", None, "Kept.Release-GRP"):
        releases.append(db.execute(
            "INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot, name)"
            " VALUES ('movie', 1, 'res=1080p', 'T', %s) RETURNING id", (name,)).fetchone()[0])
    links = {"s0": releases[0], "s1": releases[1], "s2": releases[2], "o1": releases[2]}
    for item, release in links.items():
        db.execute("UPDATE sighting SET release_id = %s, match_status = 'matched' WHERE source_item_id = %s",
                   (release, item))
    for release in releases:
        db.execute("INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, state,"
                   " completed_release_id) VALUES (%s, 'movie', 1, 'res=1080p', 'T', 'completed', %s)",
                   (member, release))
    r = client.post("/api/ingest/v1/withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": ["s0", "s1", "s2"], "force": True})
    snapshot("result", [r.status_code, r.json()])
    assert eventually(lambda: db.execute("SELECT count(*) FROM claim_event").fetchone()[0] >= 2)
    snapshot("events", db.execute(
        "SELECT c.completed_release_id = ANY(%s), e.kind, e.reason, e.actor_id, e.expires_at"
        " FROM claim_event e JOIN claim c ON c.id = e.claim_id ORDER BY e.reason",
        (releases[:1],)).fetchall())
    snapshot("claims", db.execute("SELECT state FROM claim ORDER BY id").fetchall())


# ---------------------------------------------------------------- live items


def test_live_items_page_by_page(client, db, source, snapshot):
    post_sightings(client, ["c", "a", "b", "d", "e"])
    assert eventually(lambda: len(rows(db)) == 5)
    client.post("/api/ingest/v1/withdrawals", headers=auth(), json={"contract": "1.0", "source_item_ids": ["b"]})
    assert eventually(lambda: sum(x["withdrawn"] for x in rows(db)) == 1)
    cursor, pages = None, []
    while True:
        params = {"limit": 2} | ({"cursor": cursor} if cursor else {})
        r = client.get("/api/ingest/v1/items", headers=auth(), params=params)
        body = r.json()
        pages.append([r.status_code, body["contract"], body["source_item_ids"], body["next_cursor"] is not None])
        cursor = body["next_cursor"]
        if not cursor:
            break
    snapshot("pages", pages)
    r = client.get("/api/ingest/v1/items", headers=auth())
    snapshot("all", [r.status_code, r.json()["source_item_ids"], r.json()["next_cursor"]])
    for label, params in {
        "zero limit": {"limit": 0},
        "huge limit": {"limit": 99999},
        "empty cursor": {"cursor": ""},
        "past the end": {"cursor": "999999999"},
    }.items():
        r = client.get("/api/ingest/v1/items", headers=auth(), params=params)
        snapshot(label, [r.status_code, r.json()["source_item_ids"], r.json()["next_cursor"] is not None])
    for label, params in {"bad cursor": {"cursor": "abc"}, "negative": {"cursor": "-1"},
                          "long": {"cursor": "1" * 20}, "bad limit": {"limit": "x"}}.items():
        r = client.get("/api/ingest/v1/items", headers=auth(), params=params)
        snapshot(label, [r.status_code, r.json()])
    r = client.get("/api/ingest/v1/request-items", headers=auth())
    snapshot("requests", [r.status_code, r.json()])


# ---------------------------------------------------------------- requests


def request(item_id: str, **extra) -> dict:
    return {"source_item_id": item_id, "name": f"Movie {item_id} 1080p",
            "requested_at": "2026-01-02T03:04:05Z", **extra}


REQUEST_COLUMNS = ("source_item_id, name, url, requested_at, status, claimed_on_tracker, reward_amount,"
                   " reward_unit, evidence, external_ids, match_status, opened_at IS NOT NULL AS opened,"
                   " dismissed_at IS NOT NULL AS dismissed, withdrawn_at IS NOT NULL AS withdrawn")


def test_requests_are_stored_and_replayed(client, db, source, snapshot):
    batch = {"contract": "1.0", "requests": [
        request("r1", reward={"amount": 2.675, "unit": " BP "}, claimed_on_tracker=False,
                evidence={"resolution": "2160p"}, url="https://t.example/r1"),
        request("r2", status="pending"),
        request("r3", reward={"amount": 10, "unit": "GB"}, status="filled"),
    ]}
    r = client.post("/api/ingest/v1/requests", headers=auth(), json=batch)
    snapshot("first", [r.status_code, r.json()])
    assert eventually(lambda: len(rows(db, "tracker_request", "id")) == 3)
    snapshot("rows", rows(db, "tracker_request", REQUEST_COLUMNS))
    r = client.post("/api/ingest/v1/requests", headers=auth(), json=batch)
    snapshot("replay", [r.status_code, r.json()])

    db.execute("UPDATE tracker_request SET match_status = 'matched', dismissed_at = now()")
    batch["requests"][1]["status"] = "open"
    r = client.post("/api/ingest/v1/requests", headers=auth(), json=batch)
    snapshot("changed", [r.status_code, r.json()])
    assert eventually(lambda: db.execute(
        "SELECT count(*) FROM tracker_request WHERE match_status = 'pending'").fetchone()[0] == 1)
    snapshot("changed rows", rows(db, "tracker_request", REQUEST_COLUMNS))
    snapshot("checkpoint", db.execute("SELECT checkpoint, last_batch_size FROM release_source").fetchone())

    r = client.post("/api/ingest/v1/requests", headers=auth(),
                    json={"contract": "1.0", "requests": [request("x", reward={"amount": "1,000", "unit": "x"})]})
    snapshot("invalid", [r.status_code, r.json()])


def test_request_withdrawals(client, db, source, snapshot):
    r = client.post("/api/ingest/v1/requests", headers=auth(),
                    json={"contract": "1.0", "requests": [request(f"r{i:02}") for i in range(25)]})
    assert r.status_code == 200, r.text
    assert eventually(lambda: len(rows(db, "tracker_request", "id")) == 25)
    # From 20 live requests the 30% guard applies.
    r = client.post("/api/ingest/v1/request-withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": [f"r{i:02}" for i in range(8)]})
    snapshot("mass", [r.status_code, r.json()])
    r = client.post("/api/ingest/v1/request-withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": [f"r{i:02}" for i in range(7)] + ["zz"]})
    snapshot("withdrawn", [r.status_code, r.json()])
    # 18 left: under 20 the guard is off.
    r = client.post("/api/ingest/v1/request-withdrawals", headers=auth(),
                    json={"contract": "1.0", "source_item_ids": [f"r{i:02}" for i in range(7, 20)]})
    snapshot("small list", [r.status_code, r.json()])
    r = client.get("/api/ingest/v1/request-items", headers=auth())
    snapshot("live", [r.status_code, r.json()])
    r = client.post("/api/ingest/v1/request-withdrawals", headers=auth(), json={"contract": "2", "source_item_ids": ["a"]})
    snapshot("contract", [r.status_code, r.json()])


# ---------------------------------------------------------------- status


def test_status_reports(client, db, source, snapshot):
    for label, body in {
        "ok": {"key": "poll", "label": "  Polling  ", "state": "degraded", "detail": "slow" * 200, "ttl_seconds": 60},
        "again": {"key": "poll", "label": "Polling", "state": "ok"},
        "blank detail": {"key": "other", "label": "Other", "state": "down", "detail": ""},
        "array": [],
        "no key": {"label": "x", "state": "ok"},
        "non-ascii key": {"key": "é", "label": "x", "state": "ok"},
        "long key": {"key": "k" * 65, "label": "x", "state": "ok"},
        "blank label": {"key": "k", "label": "  ", "state": "ok"},
        "state": {"key": "k", "label": "x", "state": "up"},
        "detail": {"key": "k", "label": "x", "state": "ok", "detail": 5},
        "ttl": {"key": "k", "label": "x", "state": "ok", "ttl_seconds": 29},
        "ttl float": {"key": "k", "label": "x", "state": "ok", "ttl_seconds": 60.0},
        "ttl bool": {"key": "k", "label": "x", "state": "ok", "ttl_seconds": True},
    }.items():
        r = client.post("/api/ingest/v1/status", headers=auth(), json=body)
        snapshot(label, [r.status_code, r.json()])
    assert eventually(lambda: db.execute("SELECT count(*) FROM extension_status").fetchone()[0] == 2)
    snapshot("rows", db.execute(
        "SELECT key, label, state, length(detail), detail IS NULL, ttl_seconds FROM extension_status ORDER BY key"
    ).fetchall())
