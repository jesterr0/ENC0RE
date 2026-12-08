"""Withdrawn sightings (docs/scope/withdrawn-sightings.md, release source contract 1.3)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from enc0re import ingest
from enc0re.catalog.browse import BrowseQuery, browse, series_seasons
from enc0re.claiming import Work, check_work
from enc0re.matching.apply import process_sighting
from enc0re.matching.queue import requeue
from enc0re.models import Claim, ClaimEvent, Release, ReleaseSource, Sighting, User
from enc0re.releases import ReleaseFilter, list_releases
from enc0re.stats import compute
from tests.conftest import login, make_user
from tests.test_api_tokens import bearer, new_token
from tests.test_completion import PACK, T0, claim_id, count, sighting, source  # noqa: F401
from tests.test_ingest import create_source, item, manager, post, sightings  # noqa: F401

UNIT = Work("tv", 1399, 1, "res=2160p")


def withdraw_http(client, token, ids, **over):
    body = {"contract": "1.3", "source_item_ids": ids, **over}
    return client.post(
        "/api/ingest/v1/withdrawals",
        json=body,
        headers={"Authorization": f"Bearer {token}", "X-CSRF-Token": ""},
    )


def items_http(client, token, **params):
    return client.get(
        "/api/ingest/v1/items", params=params, headers={"Authorization": f"Bearer {token}"}
    )


def fill(client, token, n: int) -> None:
    r = post(client, token, {"contract": "1.3", "sightings": [item(i) for i in range(n)]})
    assert r.status_code == 200 and r.json()["created"] == n, r.text


def withdraw(db, src, ids, force=True):
    result = ingest.withdraw(db, src, {"contract": "1.3", "source_item_ids": ids, "force": force})
    db.commit()
    db.expire_all()
    return result


def match(db, sid):
    d = process_sighting(db, sid)
    db.commit()
    db.expire_all()
    return d


# ---------------------------------------------------------------- the contract


@pytest.fixture
def token(manager) -> str:  # noqa: F811
    return create_source(manager)["token"]


def test_withdraw_counts_and_replay(manager, db, token):  # noqa: F811
    fill(manager, token, 10)
    r = withdraw_http(manager, token, ["item-1", "item-2", "nope"])
    assert r.status_code == 200, r.text
    assert r.json() == {"contract": "1.3", "withdrawn": 2, "unknown": 1, "already_withdrawn": 0}
    # A replay (and a repeated ID) is safe.
    again = withdraw_http(manager, token, ["item-1", "item-2", "item-2", "nope"]).json()
    assert (again["withdrawn"], again["unknown"], again["already_withdrawn"]) == (0, 1, 2)
    gone = {s.source_item_id for s in sightings(db) if s.withdrawn_at is not None}
    assert gone == {"item-1", "item-2"}


def test_items_pages_live_ids_in_a_stable_order(manager, token):  # noqa: F811
    fill(manager, token, 7)
    withdraw_http(manager, token, ["item-3"])
    seen, cursor = [], None
    while True:
        page = items_http(manager, token, limit=2, **({"cursor": cursor} if cursor else {}))
        assert page.status_code == 200, page.text
        body = page.json()
        assert body["contract"] == "1.5" and len(body["source_item_ids"]) <= 2
        seen += body["source_item_ids"]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [f"item-{i}" for i in range(7) if i != 3]
    # The default page holds everything.
    assert items_http(manager, token).json()["source_item_ids"] == seen
    bad = items_http(manager, token, cursor="x1")
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_cursor"


def test_a_batch_restores_a_withdrawn_item(manager, db, token):  # noqa: F811
    fill(manager, token, 10)
    withdraw_http(manager, token, ["item-1"])
    s = next(s for s in sightings(db) if s.source_item_id == "item-1")
    s.match_status, s.match_reason = "matched", "no_active_claim"
    db.commit()
    # Identical content: still restored, and counted as updated.
    r = post(manager, token, {"contract": "1.0", "sightings": [item(1)]})
    assert r.json()["updated"] == 1 and r.json()["unchanged"] == 0
    s = next(s for s in sightings(db) if s.source_item_id == "item-1")
    assert s.withdrawn_at is None and s.match_status == "pending"
    assert (
        post(manager, token, {"contract": "1.0", "sightings": [item(1)]}).json()["unchanged"] == 1
    )


def test_errors(manager, db, token, client):  # noqa: F811
    fill(manager, token, 10)
    assert withdraw_http(manager, "cs_wrong", ["item-1"]).status_code == 401
    assert items_http(manager, "cs_wrong").status_code == 401

    old = withdraw_http(manager, token, ["item-1"], contract="1.2")
    assert old.status_code == 422 and old.json()["detail"]["code"] == "unsupported_contract"
    assert old.json()["detail"]["supported"] == ["1.3", "1.4", "1.5"]
    for ids in ([], [f"x{i}" for i in range(501)], [7], [""], "item-1"):
        r = withdraw_http(manager, token, ids)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_batch", ids
    assert withdraw_http(manager, token, ["item-1"], force="yes").status_code == 422

    big = withdraw_http(manager, token, ["x" * 255] * 9000)
    assert big.status_code == 413

    src = db.scalar(select(ReleaseSource))
    src.enabled = False
    db.commit()
    r = withdraw_http(manager, token, ["item-1"])
    assert r.status_code == 403 and r.json()["detail"]["code"] == "source_disabled"
    # Listing is a read: a disabled source may still diff.
    assert items_http(manager, token).status_code == 200


def test_mass_withdrawal_guard(manager, token):  # noqa: F811
    fill(manager, token, 100)
    r = withdraw_http(manager, token, [f"item-{i}" for i in range(30)])
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert (detail["code"], detail["live"], detail["requested"]) == ("mass_withdrawal", 100, 30)
    # Unknown and already-withdrawn IDs don't count towards it.
    ok = withdraw_http(manager, token, [f"item-{i}" for i in range(29)] + ["nope"])
    assert ok.status_code == 200 and ok.json()["withdrawn"] == 29
    # 29 of the 71 left is over 30%: refused, then accepted with force.
    more = [f"item-{i}" for i in range(29, 58)]
    assert withdraw_http(manager, token, more).status_code == 409
    forced = withdraw_http(manager, token, more, force=True)
    assert forced.status_code == 200 and forced.json()["withdrawn"] == 29


def test_versions_list_1_3(client):
    assert client.get("/api/version").json()["contracts"]["release_source"][-1] == "1.5"


# ---------------------------------------------------------------- release counting


def counted(db, member: User) -> dict:
    db.expire_all()
    tv = BrowseQuery(media_type="tv", variant_key="res=2160p")
    needs = browse(db, tv).items
    everything = browse(
        db, BrowseQuery(media_type="tv", variant_key="res=2160p", availability="all")
    )
    suggest = browse(
        db, BrowseQuery(media_type="tv", variant_key="res=1080p", has_variant="res=2160p")
    )
    return {
        "needs": [(i.tmdb_id, i.season_number) for i in needs],
        "state": {(i.tmdb_id, i.season_number): i.state for i in everything.items},
        "has_2160p": [(i.tmdb_id, i.season_number) for i in suggest.items],
        "claim_form": len(check_work(db, member, UNIT).releases),
        "releases": list_releases(db, ReleaseFilter(), page=1, page_size=50)[0],
        "stats": compute(db, (2026, 11), (2026, 12), with_points=False).totals.releases,
    }


def test_withdrawn_release_stops_counting(db, client, claim_id):  # noqa: F811
    tracker = source(db)
    sid = sighting(db, tracker)
    assert match(db, sid).reason == "completed"
    ann = db.scalar(select(User).where(User.username == "ann"))
    before = counted(db, ann)
    assert before["needs"] == [] and before["state"][(1399, 1)] == "released"
    assert (before["has_2160p"], before["claim_form"], before["releases"], before["stats"]) == (
        [(1399, 1)],
        1,
        1,
        1,
    )

    assert withdraw(db, tracker, ["1"]).withdrawn == 1
    after = counted(db, ann)
    assert after["needs"] == [(1399, 1)] and after["state"][(1399, 1)] == "open"
    assert (after["has_2160p"], after["claim_form"], after["releases"], after["stats"]) == (
        [],
        0,
        0,
        0,
    )
    # Read API and title history agree.
    login(client, "ann")
    api = client.get("/api/v1/releases", headers=bearer(new_token(client)["token"]))
    assert api.json()["total"] == 0
    assert client.get("/api/titles/tv/1399/history").json()["releases"] == []

    # The claim stays completed, with a history entry; the row and sighting are kept.
    claim = db.get(Claim, claim_id)
    assert claim.state == "completed" and claim.completed_release_id is not None
    events = list(
        db.scalars(
            select(ClaimEvent).where(ClaimEvent.claim_id == claim_id).order_by(ClaimEvent.id)
        )
    )
    assert [e.kind for e in events] == ["completed", "withdrawn"]
    assert events[1].reason == f"Release {PACK} withdrawn from Tracker."
    assert count(db, Release) == 1
    s = db.get(Sighting, sid)
    assert (s.match_status, s.match_reason) == ("matched", "completed")

    # Sent again: it counts again, the completion untouched, no second entry.
    r = ingest.submit(
        db,
        tracker,
        {
            "contract": "1.3",
            "sightings": [
                {
                    "source_item_id": "1",
                    "raw_name": PACK,
                    "published_at": (T0 + timedelta(hours=24)).isoformat(),
                    "url": "https://tracker.example/t/1",
                    "external_ids": {"tmdb": {"media_type": "tv", "id": 1399}},
                }
            ],
        },
    )
    db.commit()
    assert r.updated == 1
    assert counted(db, ann)["claim_form"] == 1
    s = db.get(Sighting, sid)
    assert (s.withdrawn_at, s.match_reason) == (None, "completed")
    assert count(db, ClaimEvent, ClaimEvent.claim_id == claim_id) == 2


def test_a_release_seen_elsewhere_keeps_counting(db, client, claim_id):  # noqa: F811
    tracker, archive = source(db), source(db, "archive", "observe")
    match(db, sighting(db, tracker))
    match(db, sighting(db, archive, name=PACK.replace(".", " "), item="a1", hours=25))
    withdraw(db, tracker, ["1"])
    ann = db.scalar(select(User).where(User.username == "ann"))
    assert counted(db, ann)["claim_form"] == 1
    assert count(db, ClaimEvent, ClaimEvent.kind == "withdrawn") == 0

    (row,) = list_releases(db, ReleaseFilter(), page=1, page_size=50)[1]
    assert [(s.source, s.withdrawn) for s in row.seen_on] == [("tracker", True), ("archive", False)]
    # "Seen on" means live there.
    assert list_releases(db, ReleaseFilter(seen_on="tracker"), page=1, page_size=50)[0] == 0
    assert list_releases(db, ReleaseFilter(not_seen_on="tracker"), page=1, page_size=50)[0] == 1
    login(client, "ann")
    page = client.get("/api/releases").json()
    assert [s["withdrawn"] for s in page["items"][0]["seen_on"]] == [True, False]
    api = client.get("/api/v1/releases", headers=bearer(new_token(client)["token"])).json()
    assert [s["source"] for s in api["items"][0]["seen_on"]] == ["archive"]

    # The archive's goes too: now it stops counting, and the claim gets its entry.
    withdraw(db, archive, ["a1"])
    assert counted(db, ann)["claim_form"] == 0
    assert count(db, ClaimEvent, ClaimEvent.kind == "withdrawn") == 1


def test_releases_from_before_sightings_keep_counting(db, claim_id):  # noqa: F811
    db.add(
        Release(
            media_type="tv",
            tmdb_id=1399,
            season_number=1,
            variant_key="res=2160p",
            title_snapshot="Show",
        )
    )
    db.commit()
    ann = db.scalar(select(User).where(User.username == "ann"))
    assert counted(db, ann)["claim_form"] == 1


def test_an_unlisted_season_goes_with_its_release(db, claim_id):  # noqa: F811
    tracker = source(db)
    sid = sighting(db, tracker, name="Show.S07.2160p.WEB-DL-GRP", item="7")
    match(db, sid)
    assert 7 in [s.season_number for s in series_seasons(db, 1399)]
    withdraw(db, tracker, ["7"])
    assert 7 not in [s.season_number for s in series_seasons(db, 1399)]


# ---------------------------------------------------------------- review and matching


def test_withdrawn_sighting_leaves_review(db, client, claim_id):  # noqa: F811
    mirror = source(db, "mirror", "review")
    sid = sighting(db, mirror)
    assert match(db, sid).reason == "untrusted_source"
    make_user(db, "boss", role="manager")
    login(client, "boss")
    assert client.get("/api/sightings").json()["unresolved"] == 1

    withdraw(db, mirror, ["1"])
    page = client.get("/api/sightings").json()
    assert page["unresolved"] == 0 and page["items"] == []
    s = db.get(Sighting, sid)
    assert (s.match_status, s.match_reason, s.claim_id) == ("ignored", "withdrawn", None)
    shown = client.get("/api/sightings", params={"status": "all"}).json()["items"][0]
    assert shown["withdrawn_at"] is not None and shown["message"]
    for action in ("rematch", "confirm"):
        r = client.post(f"/api/sightings/{sid}/{action}")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "withdrawn"
    # A reparse leaves it alone.
    requeue(db, statuses=("ignored",))
    db.commit()
    db.expire_all()
    assert db.get(Sighting, sid).match_status == "ignored"


def test_a_pending_withdrawn_sighting_is_not_matched(db, claim_id):  # noqa: F811
    tracker = source(db)
    sid = sighting(db, tracker)
    withdraw(db, tracker, ["1"])
    assert process_sighting(db, sid) is None
    db.rollback()
    assert db.get(Claim, claim_id).state == "active"
    assert count(db, Release) == 0
