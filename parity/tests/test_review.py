"""Operator review: the sightings queue, dismiss, rematch, confirm, resolve,
bulk actions, manual completion, completion requests, consumers and
deliveries (from backend/tests/test_review.py)."""

import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from conftest import answer, login, make_user, run_task, set_setting
from test_matching import use_profile  # noqa: F401  (fixture)

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
PACK = "Show.S01.2160p.WEB-DL-GRP"
SOURCES = {"tracker": ("trusted", "cs_tracker"), "watch": ("observe", "cs_watch"), "mirror": ("review", "cs_mirror")}


@pytest.fixture
def world(db, client):
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title) VALUES ('tv', 1399, 'Show'), ('movie', 603, 'Movie')")
    db.execute("INSERT INTO catalog_season (series_id, season_number) VALUES (1399, 1), (1399, 2)")
    ann = make_user(db, "ann")
    claim = db.execute(
        "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot, created_at)"
        " VALUES (%s, 'tv', 1399, 1, 'res=2160p', 'Show', %s) RETURNING id", (ann, T0)).fetchone()[0]
    for name, (mode, token) in SOURCES.items():
        db.execute("INSERT INTO release_source (name, label, mode, token_hash) VALUES (%s, %s, %s, %s)",
                   (name, name.title(), mode, hashlib.sha256(token.encode()).hexdigest()))
    set_setting(db, "matching.group_tags", ["GRP"])
    set_setting(db, "matching.tolerance_hours", 6)
    make_user(db, "boss", "manager")
    make_user(db, "root", "admin")
    login(client, "boss")
    return {"db": db, "claim": claim}


def ingest(client, *items, source="tracker"):
    body = {"contract": "1.0", "sightings": [
        {"source_item_id": str(n), "raw_name": name, "external_ids": ids,
         "published_at": (T0 + timedelta(hours=hours)).isoformat(), **extra}
        for n, name, ids, hours, extra in items]}
    r = client.post("/api/ingest/v1/sightings", headers={"Authorization": f"Bearer {SOURCES[source][1]}"},
                    json=body)
    assert r.status_code == 200, r.text


def item(n, name=PACK, ids=SHOW, hours=24, **extra):
    return (n, name, ids, hours, extra)


def match():
    run_task("release-matching")


def items(client, **params):
    return client.get("/api/sightings", params=params).json()["items"]


def side_effects(world):
    db = world["db"]
    rows = lambda sql: [list(r) for r in db.execute(sql)]  # noqa: E731
    return {
        "sightings": rows("SELECT source_item_id, match_status, match_reason, match_detail, resolved_evidence - 'by',"
                          " confirmed_at IS NOT NULL, claim_id IS NOT NULL FROM sighting ORDER BY id"),
        "claims": rows("SELECT state, completion_mode, close_reason, completed_sighting_id IS NOT NULL,"
                       " completed_release_id IS NOT NULL, completion_requested_at IS NOT NULL FROM claim ORDER BY id"),
        "events": rows("SELECT kind, reason FROM claim_event ORDER BY id"),
        "outbox": rows("SELECT type, payload->'completion' FROM outbox_event ORDER BY created_at, type"),
        "inbox": rows("SELECT kind, title, message FROM inbox_notice ORDER BY id"),
        "activity": rows("SELECT actor_name, action, target_type, target_label, details FROM activity_entry ORDER BY id"),
    }


# ---------------------------------------------------------------- the queue


def test_list_dismiss_and_rematch(client, world, snapshot):
    ingest(client, item(1, hours=2), item(2, name="Show.S01E01.2160p-GRP"), item(3, name="Other.Show.DVD5", ids={}))
    match()
    for label, params in {
        "default": {}, "all": {"status": "all"}, "ignored": {"status": "ignored"},
        "text": {"q": "s01e01", "status": "ignored"}, "like": {"q": "100%_", "status": "all"},
        "reason": {"reason": "no_external_ids"}, "page": {"status": "all", "page": 2, "page_size": 2},
        "bad": {"status": "", "q": "x" * 101, "reason": "r" * 65, "page": 0, "page_size": 101, "source_id": "x"},
    }.items():
        snapshot(f"list {label}", answer(client.get("/api/sightings", params=params)))
    tracker = world["db"].execute("SELECT id FROM release_source WHERE name = 'tracker'").fetchone()[0]
    snapshot("by source", answer(client.get("/api/sightings", params={"source_id": tracker, "status": "all"})))

    (s,) = [i for i in items(client) if i["reason"] == "tolerance_window"]
    snapshot("dismiss", answer(client.post(f"/api/sightings/{s['id']}/dismiss", json={"reason": " uploaded early "})))
    snapshot("dismiss long", answer(client.post(f"/api/sightings/{s['id']}/dismiss", json={"reason": "x" * 501})))
    snapshot("dismiss missing", answer(client.post("/api/sightings/999999/dismiss", json={})))
    snapshot("rematch", answer(client.post(f"/api/sightings/{s['id']}/rematch")))
    match()
    snapshot("after", answer(client.get("/api/sightings")))
    snapshot("rematch missing", answer(client.post("/api/sightings/999999/rematch")))
    snapshot("effects", side_effects(world))


def test_confirm_a_review_source(client, world, snapshot):
    ingest(client, item(1), source="mirror")
    match()
    (s,) = items(client)
    url = f"/api/sightings/{s['id']}/confirm"
    snapshot("no body", answer(client.post(url)))
    snapshot("empty", answer(client.post(url, json={})))
    snapshot("stale", answer(client.post(url, json={"updated_at": T0.isoformat()})))
    snapshot("naive", answer(client.post(url, json={"updated_at": "2026-01-01T00:00:00"})))
    snapshot("confirmed", answer(client.post(url, json={"updated_at": s["updated_at"]})))
    snapshot("again", answer(client.post(url, json={"updated_at": s["updated_at"]})))
    snapshot("dismiss completed", answer(client.post(f"/api/sightings/{s['id']}/dismiss", json={})))
    snapshot("effects", side_effects(world))


def test_withdrawn_sightings(client, world, snapshot):
    ingest(client, item(1, hours=2))
    match()
    (s,) = items(client)
    world["db"].execute("UPDATE sighting SET withdrawn_at = now()")
    for label, (path, body) in {
        "rematch": ("rematch", None),
        "confirm": ("confirm", {"updated_at": s["updated_at"]}),
        "resolve": ("resolve", {"updated_at": s["updated_at"], "attributes": {"res": "2160p"}}),
        "dismiss": ("dismiss", {}),
    }.items():
        snapshot(label, answer(client.post(f"/api/sightings/{s['id']}/{path}", json=body)))


# ---------------------------------------------------------------- resolving


def test_resolve_a_variant(client, world, snapshot, use_profile):
    use_profile({
        "attributes": [
            {"key": "res", "label": "Resolution", "values": [{"key": "2160p", "label": "2160p"}]},
            {"key": "dr", "label": "Dynamic range", "default": "sdr", "values": [
                {"key": "sdr", "label": "SDR"}, {"key": "hdr10", "label": "HDR10"}, {"key": "dv", "label": "Dolby Vision"}]}],
        "variants": [{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}],
        "qualifiers": [{"key": "cut", "label": "Cut", "values": [{"key": "extended", "label": "Extended"}]}],
    })
    world["db"].execute("UPDATE claim SET variant_key = 'dr=hdr10|res=2160p'")
    ingest(client, item(1, name="Show.S01.2160p.WEB-DL.HDR-GRP", evidence={"dynamic_range": ["dv", "hdr10"]}))
    match()
    (s,) = items(client)
    url = f"/api/sightings/{s['id']}/resolve"

    def post(attributes, updated_at=s["updated_at"], **extra):
        return answer(client.post(url, json={"updated_at": updated_at, "attributes": attributes, **extra}))

    snapshot("before", s)
    snapshot("unknown attribute", post({"no'pe": "x"}))
    snapshot("unknown value", post({"dr": "hlg"}))
    snapshot("value required", post({"dr": None}))
    snapshot("qualifier none", post({"cut": None, "dr": "hlg"}))
    snapshot("stale", post({"dr": "hdr10"}, T0.isoformat()))
    snapshot("missing time", answer(client.post(url, json={"attributes": {"dr": "hdr10"}})))
    snapshot("too many", post({f"k{i}": "x" for i in range(17)}))
    snapshot("bad types", post({"dr": 5}, season=-1, title="x"))
    out = client.post(url, json={"updated_at": s["updated_at"], "attributes": {"dr": "hdr10", "cut": None}})
    snapshot("resolved", answer(out))
    snapshot("after completed", post({"dr": "dv"}, out.json()["updated_at"]))
    snapshot("effects", side_effects(world))


def test_resolve_a_title_then_clear_it(client, world, snapshot):
    ingest(client, item(1, ids={}), item(2, hours=2))
    match()
    by_reason = {i["reason"]: i for i in items(client)}
    first, second = by_reason["no_external_ids"], by_reason["tolerance_window"]
    url = f"/api/sightings/{first['id']}/resolve"
    body = {"updated_at": first["updated_at"]}
    for label, extra in {
        "empty": {}, "unknown title": {"title": {"media_type": "tv", "tmdb_id": 9}},
        "movie season": {"title": {"media_type": "movie", "tmdb_id": 603}, "season": 1},
        "bad title": {"title": {"media_type": "book", "tmdb_id": 0}, "season": 1001},
    }.items():
        snapshot(label, answer(client.post(url, json={**body, **extra})))
    out = client.post(url, json={**body, "title": {"media_type": "tv", "tmdb_id": 1399}, "season": 1})
    snapshot("resolved", answer(out))
    snapshot("clear completed", answer(client.delete(url, params={"updated_at": out.json()["updated_at"]})))

    # The second sighting: resolve, then clear (no confirmation before).
    url = f"/api/sightings/{second['id']}/resolve"
    snapshot("clear unresolved", answer(client.delete(url, params={"updated_at": second["updated_at"]})))
    snapshot("clear no time", answer(client.delete(url)))
    snapshot("clear stale", answer(client.delete(url, params={"updated_at": T0.isoformat()})))
    snapshot("resolve second", answer(client.post(url, json={"updated_at": second["updated_at"],
                                                             "attributes": {"res": "2160p"}})))
    snapshot("effects", side_effects(world))


def test_clearing_keeps_an_earlier_confirmation(client, world, snapshot):
    ingest(client, item(1, hours=2))
    match()
    (s,) = items(client)
    boss = world["db"].execute("SELECT id FROM app_user WHERE username = 'boss'").fetchone()[0]
    world["db"].execute("UPDATE sighting SET confirmed_at = now(), confirmed_by = %s", (boss,))
    url = f"/api/sightings/{s['id']}/resolve"
    snapshot("resolved", answer(client.post(url, json={"updated_at": s["updated_at"], "attributes": {"res": "2160p"}})))
    snapshot("cleared", answer(client.delete(url, params={"updated_at": s["updated_at"]})))


def test_observe_and_settled_sightings_cant_be_resolved(client, world, snapshot):
    ingest(client, item(1, ids={}), source="watch")
    ingest(client, item(2, name="Show.S02.2160p.WEB-DL-GRP"))
    match()
    for s in sorted(items(client, status="all"), key=lambda i: i["source"]):
        r = client.post(f"/api/sightings/{s['id']}/resolve",
                        json={"updated_at": s["updated_at"], "attributes": {"res": "2160p"}})
        snapshot(s["source"], answer(r))


# ---------------------------------------------------------------- bulk


def bulk(client, **body):
    preview = client.post("/api/sightings/bulk", json={**body, "dry_run": True})
    assert preview.status_code == 200, preview.text
    return answer(client.post("/api/sightings/bulk", json={**body, "expected": preview.json()["count"]}))


def test_bulk_dismiss(client, world, snapshot):
    ingest(client, item(1, name="Other.Show.1997.NTSC.DVD5"), item(2, name="Other.Show.2160p.UHD.BluRay"),
           item(3, hours=2))
    match()
    snapshot("page", answer(client.get("/api/sightings")))
    snapshot("narrowed", answer(client.get("/api/sightings", params={"reason": "no_group"})))
    body = {"action": "dismiss", "reason": "no_group", "q": "dvd5", "note": " not ours "}
    snapshot("stale count", answer(client.post("/api/sightings/bulk", json={**body, "expected": 5})))
    snapshot("no count", answer(client.post("/api/sightings/bulk", json=body)))
    snapshot("dry run", answer(client.post("/api/sightings/bulk", json={**body, "dry_run": True})))
    snapshot("dismissed", bulk(client, **body))
    snapshot("rest", bulk(client, action="dismiss", reason="no_group"))
    snapshot("nothing", bulk(client, action="dismiss", reason="nope"))
    for label, bad in {
        "no action": {}, "bad action": {"action": "burn", "status": "x"},
        "bad fields": {"action": "dismiss", "q": "x" * 101, "reason": "r" * 65, "note": "n" * 501,
                       "expected": -1, "dry_run": "maybe"},
    }.items():
        snapshot(label, answer(client.post("/api/sightings/bulk", json=bad)))
    snapshot("effects", side_effects(world))


def test_bulk_rematch_leaves_completed_alone(client, world, snapshot):
    ingest(client, item(1), item(2, hours=2))
    match()
    snapshot("rematched", bulk(client, action="rematch", status="all"))
    match()
    snapshot("effects", side_effects(world))


def test_bulk_resolve(client, world, snapshot):
    ingest(client, item(1, name="Show.S01.WEB-DL-GRP"), item(2, name="Show.S01.BluRay-GRP"))
    ingest(client, item(3, name="Show.S01.HDTV-GRP"), source="watch")
    match()
    (reason,) = [r["code"] for r in client.get("/api/sightings").json()["reasons"]]
    body = {"action": "resolve", "reason": reason, "status": "all"}
    snapshot("no attributes", answer(client.post("/api/sightings/bulk", json={**body, "dry_run": True})))
    snapshot("bad value", answer(client.post("/api/sightings/bulk",
                                             json={**body, "attributes": {"res": "720p"}, "dry_run": True})))
    snapshot("resolved", bulk(client, **body, attributes={"res": "2160p"}))
    match()
    snapshot("items", answer(client.get("/api/sightings", params={"status": "all"})))
    snapshot("effects", side_effects(world))


# ---------------------------------------------------------------- completion


def test_manual_completion_from_a_review_item(client, world, snapshot):
    ingest(client, item(1, hours=2))
    match()
    (s,) = items(client)
    path = f"/api/claims/{world['claim']}/complete"
    for label, body in {
        "blank": {"reason": "  "}, "missing": {}, "null": {"reason": None}, "long": {"reason": "x" * 501},
        "stale": {"reason": "Checked", "sighting_id": s["id"], "sighting_updated_at": T0.isoformat()},
        "no sighting": {"reason": "Checked", "sighting_id": 999999},
    }.items():
        snapshot(label, answer(client.post(path, json=body)))
    snapshot("no claim", answer(client.post("/api/claims/999999/complete", json={"reason": "x"})))
    r = client.post(path, json={"reason": " Checked the upload log ", "sighting_id": s["id"],
                                "sighting_updated_at": s["updated_at"]})
    snapshot("completed", answer(r))
    snapshot("again", answer(client.post(path, json={"reason": "again"})))
    snapshot("dismiss", answer(client.post(f"/api/sightings/{s['id']}/dismiss", json={})))
    snapshot("rematch", answer(client.post(f"/api/sightings/{s['id']}/rematch")))
    snapshot("effects", side_effects(world))


@pytest.mark.parametrize("admin_only", [False, True])
def test_manual_completion_permission(client, world, snapshot, admin_only):
    if admin_only:
        set_setting(world["db"], "claims.manual_completion_role", "admin")
    path = f"/api/claims/{world['claim']}/complete"
    snapshot("manager", answer(client.post(path, json={"reason": "Checked"})))
    snapshot("manager queue", answer(client.get("/api/completion-requests")))
    with client.browser(same_address=False) as root:
        login(root, "root")
        snapshot("admin", answer(root.post(path, json={"reason": "Checked"})))


def test_completion_requests(client, world, snapshot):
    cid = world["claim"]
    path = f"/api/claims/{cid}/completion-request"
    decision = f"/api/claims/{cid}/completion-decision"
    with client.browser(same_address=False) as ann:
        login(ann, "ann")
        body = {"reason": "Uploaded the season pack", "release_url": "https://tracker.example/42"}
        assert ann.post(path, json=body).status_code == 204
        snapshot("member queue", answer(ann.get("/api/completion-requests")))
        (item_,) = client.get("/api/completion-requests").json()
        snapshot("queue", answer(client.get("/api/completion-requests")))
        approval = {"decision": "approve", "requested_at": item_["requested_at"]}
        snapshot("member decides", answer(ann.post(decision, json=approval)))
        for label, bad in {
            "missing": {}, "bad": {"decision": "maybe", "requested_at": "x", "reason": "r" * 501},
            "stale": {"decision": "approve", "requested_at": T0.isoformat()},
            "decline without reason": {"decision": "decline", "requested_at": item_["requested_at"], "reason": " "},
        }.items():
            snapshot(label, answer(client.post(decision, json=bad)))
        snapshot("declined", answer(client.post(decision, json={**approval, "decision": "decline",
                                                                "reason": " Link please "})))
        snapshot("declined again", answer(client.post(decision, json=approval)))
        assert ann.post(path, json=body).status_code == 204
        (item_,) = client.get("/api/completion-requests").json()
        snapshot("approved", answer(client.post(decision, json={"decision": "approve",
                                                                "requested_at": item_["requested_at"]})))
        snapshot("after", answer(client.post(decision, json={"decision": "approve",
                                                             "requested_at": item_["requested_at"]})))
        snapshot("no claim", answer(client.post("/api/claims/999999/completion-decision", json=approval)))
    snapshot("effects", side_effects(world))


# ---------------------------------------------------------------- consumers and deliveries


def test_consumers_and_deliveries(client, world, snapshot):
    db = world["db"]
    # Consumers themselves are contract 2.0, tested in test_consumers.py. The
    # error text is the one the Python core stored, so both cores show it.
    db.execute("INSERT INTO consumer (name) VALUES ('ops')")
    # The retry's activity label names the delivery id ("#1 to ops").
    db.execute("ALTER SEQUENCE outbox_delivery_id_seq RESTART")
    rows = [("e0000000-0000-0000-0000-000000000001", "failed",
             "Completion delivery failed. See the worker logs."),
            ("e0000000-0000-0000-0000-000000000002", "pending", None),
            ("e0000000-0000-0000-0000-000000000003", "delivered", None)]
    for n, (event, status, error) in enumerate(rows):
        db.execute("INSERT INTO outbox_event (id, type, version, claim_id, payload, created_at)"
                   " VALUES (%s, 'claim.completed', 1, %s, '{}', %s)",
                   (event, world["claim"] if n == 0 else None, T0 + timedelta(minutes=n)))
        db.execute("INSERT INTO outbox_delivery (event_id, consumer, status, attempts, last_error, delivered_at)"
                   " VALUES (%s, 'ops', %s, 3, %s, CASE WHEN %s = 'delivered' THEN now() END)",
                   (event, status, error, status))
    for label, params in {"default": {}, "pending": {"status": "pending"}, "delivered": {"status": "delivered"},
                          "limit": {"status": "failed", "limit": 1},
                          "bad": {"status": "gone", "limit": 501}}.items():
        r = client.get("/api/deliveries", params=params)
        snapshot(f"deliveries {label}", answer(r))
    ids = {s: i for i, s in db.execute("SELECT id, status FROM outbox_delivery")}
    snapshot("retry failed", answer(client.post(f"/api/deliveries/{ids['failed']}/retry")))
    snapshot("retry delivered", answer(client.post(f"/api/deliveries/{ids['delivered']}/retry")))
    snapshot("retry missing", answer(client.post("/api/deliveries/999999/retry")))
    snapshot("rows", [list(r) for r in db.execute(
        "SELECT status, attempts FROM outbox_delivery ORDER BY event_id")])
    snapshot("effects", side_effects(world))


@pytest.mark.parametrize(("method", "path"), [
    ("get", "/api/sightings"), ("post", "/api/sightings/1/dismiss"), ("post", "/api/sightings/1/rematch"),
    ("post", "/api/sightings/1/confirm"), ("post", "/api/sightings/1/resolve"), ("delete", "/api/sightings/1/resolve"),
    ("post", "/api/sightings/bulk"), ("post", "/api/claims/1/complete"), ("get", "/api/completion-requests"),
    ("post", "/api/claims/1/completion-decision"), ("get", "/api/consumers"), ("get", "/api/deliveries"),
    ("post", "/api/deliveries/1/retry"),
])
def test_review_needs_a_manager(client, db, method, path):
    make_user(db, "ann")
    assert client.request(method, path, headers={"X-CSRF-Token": "x"}).status_code == 401
    login(client, "ann")
    kwargs = {"json": {"reason": "x"}} if method == "post" else {}
    assert client.request(method, path, **kwargs).status_code == 403
