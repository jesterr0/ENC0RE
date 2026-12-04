"""G15 stats page (docs/scope/stats.md)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from enc0re.models import CatalogSeason, Claim, ContributionEntry, Release
from enc0re.settings import set_setting
from tests.conftest import login, make_user

RANGE = {"from": "2026-01", "to": "2026-03"}


def at(year, month, day=15, hour=12):
    return datetime(year, month, day, hour, tzinfo=UTC)


def claim(db, member, state, closed_at=None, *, season=None, tmdb_id=1, key="res=1080p"):
    c = Claim(
        member_id=member.id,
        media_type="movie" if season is None else "tv",
        tmdb_id=tmdb_id,
        season_number=season,
        variant_key=key,
        title_snapshot="t",
        state=state,
        closed_at=closed_at,
        completion_mode="manual" if state == "completed" else None,
    )
    db.add(c)
    db.commit()
    return c


def release(db, name, published_at=None, first_seen_at=None):
    db.add(
        Release(
            media_type="movie",
            tmdb_id=1,
            variant_key="res=1080p",
            title_snapshot="t",
            name=name,
            name_key=name,
            published_at=published_at,
            first_seen_at=first_seen_at or at(2026, 2),
        )
    )
    db.commit()


@pytest.fixture
def world(db):
    ann = make_user(db, "ann")
    bob = make_user(db, "bob")
    boss = make_user(db, "boss", role="manager")
    db.add_all(
        [
            CatalogSeason(series_id=7, season_number=1, episode_count=10),
            CatalogSeason(series_id=7, season_number=2, episode_count=8),
        ]
    )
    db.commit()
    # ann: two movies in January, one at the very first instant (UTC).
    claim(db, ann, "completed", at(2026, 1), tmdb_id=1)
    claim(db, ann, "completed", datetime(2026, 1, 1, tzinfo=UTC), tmdb_id=2)
    # bob: a season in March from the catalog (10 episodes).
    claim(db, bob, "completed", at(2026, 3), season=1, tmdb_id=7)
    # Not counted: outside the range, or not completed.
    claim(db, ann, "completed", datetime(2025, 12, 31, 23, 59, tzinfo=UTC), tmdb_id=3)
    claim(db, ann, "completed", datetime(2026, 4, 1, tzinfo=UTC), tmdb_id=4)
    claim(db, bob, "expired", at(2026, 2), tmdb_id=5)
    claim(db, bob, "canceled", at(2026, 2), tmdb_id=6)
    claim(db, bob, "active", tmdb_id=8)
    # Releases: by publication month, else first seen; one with no claim at all.
    release(db, "a", published_at=at(2026, 1), first_seen_at=at(2026, 3))
    release(db, "b", first_seen_at=at(2026, 3))
    release(db, "c", published_at=at(2025, 6))
    return ann, bob, boss


def get(client, **params):
    r = client.get("/api/stats", params={**RANGE, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_counts_per_month_member_and_totals(client, db, world):
    login(client, "ann")
    s = get(client)
    assert (s["start"], s["end"]) == ("2026-01", "2026-03")
    months = {m["month"]: m for m in s["months"]}
    assert list(months) == ["2026-01", "2026-02", "2026-03"]
    assert months["2026-01"] == {
        "month": "2026-01",
        "releases": 1,
        "movies": 2,
        "seasons": 0,
        "episodes": 0,
    }
    # Months with nothing come back as zeros.
    assert months["2026-02"] == {
        "month": "2026-02",
        "releases": 0,
        "movies": 0,
        "seasons": 0,
        "episodes": 0,
    }
    assert months["2026-03"]["releases"] == 1
    assert (months["2026-03"]["seasons"], months["2026-03"]["episodes"]) == (1, 10)

    t = s["totals"]
    assert (t["releases"], t["movies"], t["seasons"], t["episodes"]) == (2, 2, 1, 10)
    assert t["members_completed"] == 2
    assert (t["active_claims"], t["active_members"]) == (1, 3)

    members = [(m["username"], m["movies"], m["seasons"], m["episodes"]) for m in s["members"]]
    # Sorted by completions, then episodes; active members with none still listed.
    assert members == [("ann", 2, 0, 0), ("bob", 0, 1, 10), ("boss", 0, 0, 0)]
    ann = s["members"][0]
    # Last completion is all-time, not ranged.
    assert datetime.fromisoformat(ann["last_completed_at"]) == datetime(2026, 4, 1, tzinfo=UTC)
    assert ann["points"] is None and s["points"] is False
    assert s["years"] == [2026, 2025]


def test_episodes_prefer_the_contribution_entry(client, db, world):
    _, bob, _ = world
    c = claim(db, bob, "completed", at(2026, 2), season=2, tmdb_id=7)
    db.add(
        ContributionEntry(
            member_id=bob.id, kind="claim", claim_id=c.id, episodes=12, earned_at=c.closed_at
        )
    )
    # A season the catalog doesn't know counts with no episodes.
    claim(db, bob, "completed", at(2026, 2), season=1, tmdb_id=99)
    db.commit()
    login(client, "bob")
    months = {m["month"]: m for m in get(client)["months"]}
    assert (months["2026-02"]["seasons"], months["2026-02"]["episodes"]) == (2, 12)


def test_deactivated_members(client, db, world):
    ann, _, _ = world
    gone = make_user(db, "gone")
    idle = make_user(db, "idle")
    claim(db, gone, "completed", at(2026, 2), tmdb_id=11)
    gone.is_active = idle.is_active = False
    db.commit()
    login(client, "ann")
    s = get(client)
    by_name = {m["username"]: m for m in s["members"]}
    assert by_name["gone"]["active"] is False and by_name["gone"]["movies"] == 1
    assert "idle" not in by_name
    assert s["totals"]["active_members"] == 3


def test_points_for_managers_with_the_module_on(client, db, world):
    ann, _, _ = world
    db.add_all(
        [
            ContributionEntry(
                member_id=ann.id,
                kind="adjustment",
                points=Decimal("2.5"),
                earned_at=at(2026, 2),
                reason="r",
            ),
            ContributionEntry(
                member_id=ann.id,
                kind="adjustment",
                points=Decimal("4"),
                earned_at=at(2025, 2),
                reason="r",
            ),
        ]
    )
    db.commit()
    login(client, "boss")
    assert get(client)["points"] is False  # module off

    set_setting(db, "contribution.enabled", True)
    db.commit()
    s = get(client)
    assert s["points"] is True
    by_name = {m["username"]: m for m in s["members"]}
    assert (by_name["ann"]["points"], by_name["ann"]["points_all_time"]) == (2.5, 6.5)
    assert (by_name["bob"]["points"], by_name["bob"]["points_all_time"]) == (0, 0)

    client.cookies.clear()
    login(client, "ann")
    s = get(client)
    assert s["points"] is False
    assert all(m["points"] is None for m in s["members"])


def test_range_validation_and_default(client, db, world):
    login(client, "ann")
    for params in (
        {"from": "2026-04", "to": "2026-03"},
        {"from": "2026-13"},
        {"from": "26-01"},
        {"to": "2026-1"},
        {"from": "0001-01", "to": "2026-01"},
    ):
        assert client.get("/api/stats", params=params).status_code == 422, params
    s = client.get("/api/stats").json()
    assert len(s["months"]) == 12
    now = datetime.now(UTC)
    assert s["end"] == f"{now.year:04d}-{now.month:02d}"
    # `to` alone: the 12 months up to it.
    s = client.get("/api/stats", params={"to": "2026-03"}).json()
    assert (s["start"], s["end"]) == ("2025-04", "2026-03")


def test_permissions(client, db, world):
    assert client.get("/api/stats").status_code == 401
