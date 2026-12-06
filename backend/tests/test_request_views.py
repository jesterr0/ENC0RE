# ruff: noqa: F811
"""Tracker requests (backend): the Requests list, badges in Browse and Suggestions, the claim
form, the title page, the review queue and the strip setting."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from enc0re.models import (
    ActivityEntry,
    CatalogSeason,
    CatalogTitle,
    Claim,
    Release,
    TrackerRequest,
)
from tests.conftest import login, make_user
from tests.test_completion import source
from tests.test_ingest import manager  # noqa: F401

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def world(db):
    db.add_all(
        [
            CatalogTitle(media_type="movie", tmdb_id=603, title="Movie", popularity=5),
            CatalogTitle(media_type="movie", tmdb_id=604, title="Other Movie", popularity=4),
            CatalogTitle(media_type="tv", tmdb_id=1399, title="Show", popularity=3),
            CatalogSeason(series_id=1399, season_number=1),
            CatalogSeason(series_id=1399, season_number=2),
        ]
    )
    src = source(db, "tracker")
    db.commit()
    return src


def req(db, src, n, name="Movie 1999", *, tmdb=603, mt="movie", season=None, variant=None, **kw):
    kw.setdefault("match_status", "matched")
    kw.setdefault("status", "open")
    r = TrackerRequest(
        source_id=src.id,
        source_item_id=f"req-{n}",
        name=name,
        requested_at=T0 + timedelta(hours=n),
        media_type=mt if kw["match_status"] == "matched" else None,
        tmdb_id=tmdb if kw["match_status"] == "matched" else None,
        season_number=season,
        variant_key=variant,
        url=f"https://tracker.example/requests/{n}",
        **kw,
    )
    db.add(r)
    db.commit()
    return r


def names(client, **params) -> list[str]:
    r = client.get("/api/requests", params=params)
    assert r.status_code == 200, r.text
    return [i["name"] for i in r.json()["items"]]


# ---------------------------------------------------------------- list


def test_list_orders_open_by_reward_then_age_and_hides_withdrawn_and_dismissed(
    manager,
    db,
    world,
):
    req(db, world, 1, "old, no reward")
    req(db, world, 2, "rich", reward_amount=500, reward_unit="BON")
    req(db, world, 3, "poor", reward_amount=5, reward_unit="BON")
    req(db, world, 4, "pending", status="pending", reward_amount=9999, reward_unit="BON")
    req(db, world, 5, "tracker filled", status="filled")
    req(db, world, 6, "withdrawn", withdrawn_at=T0)
    req(db, world, 7, "dismissed", match_status="dismissed")
    req(db, world, 8, "no title yet", match_status="unresolved", match_reason="unknown_title")
    assert names(manager) == [
        "rich",
        "poor",
        "old, no reward",
        "no title yet",
        "pending",
        "tracker filled",
    ]
    body = manager.get("/api/requests").json()
    assert body["total"] == 6
    nothing = next(i for i in body["items"] if i["name"] == "no title yet")
    assert (nothing["match_status"], nothing["title"], nothing["state"]) == (
        "unresolved",
        None,
        "open",
    )
    assert nothing["message"] == "The IMDb ID is not in the catalog."
    assert nothing["url"] == "https://tracker.example/requests/8"
    rich = body["items"][0]
    assert (rich["title"], rich["reward_amount"], rich["reward_unit"], rich["source"]) == (
        "Movie",
        "500.00",
        "BON",
        "tracker",
    )


def test_filters(manager, db, world):
    req(db, world, 1, "open movie")
    req(db, world, 2, "open show", tmdb=1399, mt="tv", season=1)
    req(db, world, 3, "pending", status="pending")
    req(db, world, 4, "filled", status="filled")
    found = req(db, world, 5, "found by a release")
    rel = Release(
        media_type="movie",
        tmdb_id=603,
        variant_key="res=2160p",
        title_snapshot="Movie",
        name="Movie.1999.2160p-GRP",
        name_key="movie.1999.2160p-grp",
        published_at=T0 + timedelta(hours=9),
    )
    db.add(rel)
    db.flush()
    found.fulfilled_release_id = rel.id
    db.commit()
    assert set(names(manager, state="open")) == {"open movie", "open show"}
    assert names(manager, state="pending") == ["pending"]
    assert set(names(manager, state="filled")) == {"filled", "found by a release"}
    assert names(manager, media_type="tv") == ["open show"]
    assert names(manager, source="nope") == []
    assert len(names(manager, source="tracker")) == 5
    assert manager.get("/api/requests", params={"state": "bogus"}).status_code == 422


def test_claimer_shows_for_the_unit(manager, db, world):
    ann = make_user(db, "ann")
    db.add(
        Claim(
            member_id=ann.id,
            media_type="movie",
            tmdb_id=603,
            variant_key="res=2160p",
            title_snapshot="Movie",
        )
    )
    db.commit()
    req(db, world, 1, "any variant")
    req(db, world, 2, "same variant", variant="res=2160p")
    req(db, world, 3, "other variant", variant="res=1080p")
    by_name = {i["name"]: i for i in manager.get("/api/requests").json()["items"]}
    assert by_name["any variant"]["claimed_by"] == "ann"
    assert by_name["same variant"]["claimed_by"] == "ann"
    assert by_name["other variant"]["claimed_by"] is None
    assert by_name["same variant"]["variant_label"]


def test_session_counts_and_strip_setting(manager, db, world):
    s = manager.get("/api/session").json()
    assert (s["requests_enabled"], s["requests_open"], s["requests_strip"]) == (False, 0, False)
    req(db, world, 1)
    req(db, world, 2, status="filled")
    s = manager.get("/api/session").json()
    assert (s["requests_enabled"], s["requests_open"], s["requests_strip"]) == (True, 1, True)
    assert manager.get("/api/requests/settings").json() == {"strip": True}
    r = manager.patch("/api/requests/settings", json={"strip": False})
    assert r.json() == {"strip": False}
    s = manager.get("/api/session").json()
    assert (s["requests_enabled"], s["requests_strip"]) == (True, False)
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "settings.requests"))
    assert entry.details["changes"] == {"requests.strip": [True, False]}


def test_members_cannot_change_settings_or_review(manager, db, world, client):
    q = req(db, world, 1, match_status="unresolved", match_reason="unknown_title")
    client.post("/api/auth/logout")
    make_user(db, "ann")
    login(client, "ann")
    assert client.get("/api/requests").status_code == 200
    assert client.get("/api/requests/settings").status_code == 403
    assert client.patch("/api/requests/settings", json={"strip": False}).status_code == 403
    assert client.get("/api/requests/review").status_code == 403
    assert client.post(f"/api/requests/{q.id}/dismiss", json={}).status_code == 403
    assert client.post(f"/api/requests/{q.id}/title", json={}).status_code == 403


# ---------------------------------------------------------------- browse


def browse(client, path="browse", variant="res=2160p", **params):
    r = client.get(f"/api/{path}", params={"media_type": "movie", "variant": variant, **params})
    assert r.status_code == 200, r.text
    return {i["title"]: i for i in r.json()["items"]}


def test_browse_badge_and_filter_follow_the_variant(manager, db, world):
    req(db, world, 1, "any", tmdb=603, reward_amount=10, reward_unit="BON")
    req(db, world, 2, "any, richer", tmdb=603, reward_amount=70, reward_unit="BON")
    req(db, world, 3, "1080p only", tmdb=604, variant="res=1080p")
    items = browse(manager)
    assert items["Movie"]["request"] == {
        "count": 2,
        "source": "Tracker",
        "reward_amount": 70.0,
        "reward_unit": "BON",
    }
    assert items["Other Movie"]["request"] is None
    assert set(browse(manager, requested_only="true")) == {"Movie"}
    # The same titles for 1080p.
    items = browse(manager, variant="res=1080p")
    assert items["Movie"]["request"]["count"] == 2
    assert items["Other Movie"]["request"]["count"] == 1
    assert set(browse(manager, variant="res=1080p", requested_only="true")) == {
        "Movie",
        "Other Movie",
    }
    # Suggestions use the same query.
    assert set(browse(manager, "suggestions", requested_only="true")) == {"Movie"}


def test_a_season_request_badges_that_season(manager, db, world):
    req(db, world, 1, "Show S02", tmdb=1399, mt="tv", season=2)
    r = manager.get(
        "/api/browse",
        params={"media_type": "tv", "variant": "res=2160p", "requested_only": "true"},
    )
    assert [(i["title"], i["season_number"]) for i in r.json()["items"]] == [("Show", 2)]
    r = manager.get(
        "/api/browse",
        params={"media_type": "tv", "variant": "res=2160p", "group": "series"},
    )
    badges = {(i["season_number"]): i["request"] for i in r.json()["items"]}
    assert badges[2]["count"] == 1
    assert badges[1] is None


def test_closed_requests_do_not_badge(manager, db, world):
    req(db, world, 1, "tracker pending", status="pending")
    req(db, world, 2, "withdrawn", withdrawn_at=T0)
    req(db, world, 3, "unmatched", match_status="unresolved", match_reason="unknown_title")
    assert browse(manager)["Movie"]["request"] is None
    assert browse(manager, requested_only="true") == {}


# ---------------------------------------------------------------- claim form, title page


def test_claim_form_and_title_page(manager, db, world):
    req(db, world, 1, "any", reward_amount=10, reward_unit="BON")
    req(db, world, 2, "1080p", variant="res=1080p")
    req(db, world, 3, "filled", status="filled", variant="res=2160p")
    check = manager.get(
        "/api/claims/check",
        params={"media_type": "movie", "tmdb_id": 603, "variant_key": "res=2160p"},
    ).json()
    assert [r["url"] for r in check["requested_on"]] == ["https://tracker.example/requests/1"]
    assert check["requested_on"][0]["source"] == "Tracker"
    check = manager.get(
        "/api/claims/check",
        params={"media_type": "movie", "tmdb_id": 603, "variant_key": "res=1080p"},
    ).json()
    assert len(check["requested_on"]) == 2

    page = manager.get("/api/titles/movie/603/history").json()
    assert [r["name"] for r in page["requests"]] == ["any", "1080p", "filled"]
    other = manager.get("/api/titles/movie/604/history").json()
    assert other["requests"] == []


# ---------------------------------------------------------------- review


def test_review_lists_only_unresolved(manager, db, world):
    req(db, world, 1, "fine")
    req(db, world, 2, "lost", match_status="unresolved", match_reason="no_external_ids")
    req(db, world, 3, "gone", match_status="unresolved", withdrawn_at=T0)
    body = manager.get("/api/requests/review").json()
    assert [(i["name"], i["match_reason"]) for i in body["items"]] == [("lost", "no_external_ids")]
    assert body["total"] == 1


def test_set_title_requeues_and_keeps_the_answer(manager, db, world):
    q = req(db, world, 1, "lost", match_status="unresolved", match_reason="no_external_ids")
    r = manager.post(
        f"/api/requests/{q.id}/title",
        json={"media_type": "tv", "tmdb_id": 1399, "season_number": 2},
    )
    assert r.status_code == 200, r.text
    db.expire_all()
    q = db.get(TrackerRequest, q.id)
    assert q.match_status == "pending"
    assert q.title_set == {"media_type": "tv", "tmdb_id": 1399, "season_number": 2}
    assert q.title_set_by is not None
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "request.title_set"))
    assert (entry.target_type, entry.target_id) == ("request", q.id)
    assert entry.details["title"] == "Show season 2"

    # Then the worker matches it with that answer.
    from enc0re.matching.requests import process_request

    process_request(db, q.id)
    db.commit()
    db.expire_all()
    q = db.get(TrackerRequest, q.id)
    assert (q.match_status, q.media_type, q.tmdb_id, q.season_number) == ("matched", "tv", 1399, 2)


def test_set_title_checks(manager, db, world):
    q = req(db, world, 1, "lost", match_status="unresolved", match_reason="no_external_ids")
    post = lambda body, rid=q.id: manager.post(f"/api/requests/{rid}/title", json=body)  # noqa: E731
    assert post({"media_type": "movie", "tmdb_id": 999}).status_code == 422
    assert post({"media_type": "movie", "tmdb_id": 603, "season_number": 1}).status_code == 422
    assert post({"media_type": "movie", "tmdb_id": 603}).status_code == 200
    assert post({"media_type": "movie", "tmdb_id": 603}, rid=9999).status_code == 404


def test_dismiss(manager, db, world):
    q = req(db, world, 1, "lost", match_status="unresolved", match_reason="no_external_ids")
    fine = req(db, world, 2, "fine")
    assert manager.post(f"/api/requests/{fine.id}/dismiss", json={}).status_code == 409
    r = manager.post(f"/api/requests/{q.id}/dismiss", json={"reason": "not ours"})
    assert r.status_code == 200, r.text
    assert r.json()["match_status"] == "dismissed"
    assert names(manager) == ["fine"]
    assert manager.get("/api/requests/review").json()["total"] == 0
    entry = db.scalar(select(ActivityEntry).where(ActivityEntry.action == "request.dismissed"))
    assert (entry.target_label, entry.details["reason"]) == ("lost", "not ours")
    db.expire_all()
    assert db.get(TrackerRequest, q.id).dismissed_by is not None


def test_a_changed_request_leaves_the_dismissal(manager, db, world):
    """The tracker changes it (ingest upsert): back to matching."""
    q = req(db, world, 1, "lost", match_status="unresolved", match_reason="no_external_ids")
    manager.post(f"/api/requests/{q.id}/dismiss", json={})
    db.expire_all()
    assert db.get(TrackerRequest, q.id).dismissed_at is not None
    from enc0re.ingest import submit_requests

    submit_requests(
        db,
        world,
        {
            "contract": "1.4",
            "requests": [
                {
                    "source_item_id": "req-1",
                    "name": "lost, now with a reward",
                    "requested_at": T0.isoformat(),
                    "reward": {"amount": 5, "unit": "BON"},
                }
            ],
        },
    )
    db.commit()
    db.expire_all()
    q = db.get(TrackerRequest, q.id)
    assert (q.match_status, q.dismissed_at) == ("pending", None)
