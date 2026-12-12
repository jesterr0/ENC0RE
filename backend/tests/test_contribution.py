"""Contribution module (docs/scope/contribution.md, decision 0004)."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from enc0re.contribution import (
    Rules,
    award,
    backfill,
    member_view,
    notice,
    refresh_standings,
    summaries,
    value_of,
)
from enc0re.db import session_scope
from enc0re.matching.complete import complete_claim
from enc0re.models import CatalogSeason, CatalogTitle, Claim, ContributionEntry, User
from enc0re.settings import set_setting
from tests.conftest import login, make_user

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture
def world(db):
    db.add_all(
        [
            CatalogTitle(media_type="movie", tmdb_id=1, title="Movie"),
            CatalogTitle(media_type="tv", tmdb_id=2, title="Show"),
            CatalogSeason(series_id=2, season_number=1, episode_count=10),
            CatalogSeason(series_id=2, season_number=2, episode_count=None),
        ]
    )
    ann = make_user(db, "ann")
    ann.created_at = NOW - 365 * DAY
    set_setting(db, "contribution.enabled", True)
    db.commit()
    return ann


def claim(db, member, *, media_type="movie", season=None, key="res=1080p", tmdb_id=None):
    c = Claim(
        member_id=member.id,
        media_type=media_type,
        tmdb_id=tmdb_id or (1 if media_type == "movie" else 2),
        season_number=season,
        variant_key=key,
        title_snapshot="Movie" if media_type == "movie" else "Show",
    )
    db.add(c)
    db.commit()
    return c


def entry(db, member, points, days_ago, kind="adjustment"):
    db.add(
        ContributionEntry(
            member_id=member.id,
            kind=kind,
            points=Decimal(str(points)),
            earned_at=NOW - days_ago * DAY,
            reason="test",
        )
    )
    db.commit()


def entries(db):
    return db.scalars(select(ContributionEntry).order_by(ContributionEntry.id)).all()


# ---------------------------------------------------------------- earning


def test_completion_awards_once(db, world):
    c = claim(db, world)
    assert complete_claim(db, c.id, mode="manual", reason="done", actor=world) is not None
    db.commit()
    [e] = entries(db)
    assert (e.kind, e.claim_id, e.points, e.rule) == ("claim", c.id, Decimal("1.00"), "Default")
    assert e.earned_at == db.get(Claim, c.id).closed_at
    # A second completion is refused; awarding again (a replay) adds nothing.
    assert complete_claim(db, c.id, mode="manual", reason="again", actor=world) is None
    assert award(db, db.get(Claim, c.id)) is False
    db.commit()
    assert len(entries(db)) == 1


def test_concurrent_completions_award_once(db, world):
    c = claim(db, world)
    barrier = threading.Barrier(4)
    results = []

    def run():
        with session_scope() as s:
            barrier.wait()
            results.append(complete_claim(s, c.id, mode="manual", reason="race") is not None)

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False, False, False, True]
    assert db.scalar(select(func.count()).select_from(ContributionEntry)) == 1


def test_module_off_awards_nothing(db, world):
    set_setting(db, "contribution.enabled", False)
    c = claim(db, world)
    complete_claim(db, c.id, mode="manual", reason="done")
    db.commit()
    assert entries(db) == []


def test_rules_and_seasons(db, world):
    rules = Rules.model_validate(
        {
            "rules": [
                {"label": "UHD movies", "match": {"res": "2160p"}, "movie": 3},
                {"label": "Director's Cut", "match": {"cut": "directors"}, "episode": 1.25},
                {"label": "Default", "match": {}, "movie": 1, "episode": 0.5},
            ]
        }
    ).rules
    v = lambda *a, **kw: value_of(db, *a, rules=rules, round_up=kw.get("round_up", False))  # noqa: E731
    assert (v("movie", 1, None, "res=2160p").points, v("movie", 1, None, "res=2160p").rule) == (
        Decimal("3"),
        "UHD movies",
    )
    # The UHD rule values no seasons, so a UHD season falls through to the default.
    s = v("tv", 2, 1, "res=2160p")
    assert (s.points, s.episodes, s.rule) == (Decimal("5.0"), 10, "Default")
    assert v("tv", 2, 1, "cut=directors|res=1080p").points == Decimal("12.5")
    assert v("tv", 2, 1, "cut=directors|res=1080p", round_up=True).points == Decimal("13")
    # Listed without a count, or not listed at all: needs a value.
    for season in (2, 7):
        s = v("tv", 2, season, "res=1080p")
        assert (s.points, s.episodes) == (None, None)


@pytest.mark.parametrize(
    "bad",
    [
        {"rules": []},
        {"rules": [{"label": "UHD", "match": {"res": "2160p"}, "movie": 1, "episode": 1}]},
        {"rules": [{"label": "Movies only", "match": {}, "movie": 1}]},
        {"rules": [{"label": "Nothing", "match": {}}]},
        {"rules": [{"label": "Bad", "match": {"Res": "x"}, "movie": 1, "episode": 1}]},
    ],
)
def test_bad_rules(bad):
    with pytest.raises(ValueError):
        Rules.model_validate(bad)


def test_unlisted_season_needs_a_value(client, db, world):
    c = claim(db, world, media_type="tv", season=7)
    complete_claim(db, c.id, mode="manual", reason="done")
    db.commit()
    [e] = entries(db)
    assert e.points is None
    [s] = summaries(db)
    assert (s.active, s.needs_value) == (0, 1)

    make_user(db, "boss", role="manager")
    login(client, "boss")
    r = client.put(
        f"/api/contribution/entries/{e.id}/points", json={"points": 4, "reason": "8 eps"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["active_points"] == 4
    assert r.json()["summary"]["needs_value"] == 0
    assert r.json()["entries"][0]["actor"] == "boss"


def test_backfill_is_idempotent(db, world):
    set_setting(db, "contribution.enabled", False)
    for _ in range(2):
        c = claim(db, world, tmdb_id=None)
        complete_claim(db, c.id, mode="manual", reason="old")
        db.commit()
        db.execute(Claim.__table__.update().values(tmdb_id=Claim.id + 100))
    db.commit()
    set_setting(db, "contribution.enabled", True)
    assert backfill(db) == 2
    assert backfill(db) == 0
    db.commit()
    assert {e.earned_at for e in entries(db)} == {c.closed_at for c in db.scalars(select(Claim))}


# ---------------------------------------------------------------- standing


def status(db, **settings):
    for k, v in settings.items():
        set_setting(db, f"contribution.{k}", v)
    db.commit()
    [s] = summaries(db, now=NOW)
    return s


def test_window_change_moves_points(db, world):
    entry(db, world, 5, days_ago=30)
    entry(db, world, 2, days_ago=50)
    s = status(db)
    assert (s.active, s.all_time) == (5, 7)
    assert status(db, window_days=20).active == 0
    assert status(db, window_days=60).active == 7


@pytest.mark.parametrize(
    ("minimum", "expected"),
    [
        (None, "on_track"),  # no minimum: everyone is on track
        (10, "on_track"),  # exactly at the minimum
        (10.01, "below"),
        (7, "on_track"),
    ],
)
def test_status_at_the_minimum(db, world, minimum, expected):
    entry(db, world, 10, days_ago=1)
    assert status(db, minimum=minimum).status == expected


def test_at_risk_on_the_warning_edge(db, world):
    entry(db, world, 6, days_ago=1)
    # Falls off at earned + 42 days = NOW + 14 days: exactly on the warning edge.
    entry(db, world, 4, days_ago=28)
    s = status(db, minimum=10, warning_days=14)
    assert (s.active, s.falling, s.status) == (10, 4, "at_risk")
    # One day less of warning and it no longer counts as falling off.
    s = status(db, minimum=10, warning_days=13)
    assert (s.falling, s.status) == (0, "on_track")


def test_new_members_are_not_below(db, world):
    world.created_at = NOW - 10 * DAY
    db.commit()
    assert status(db, minimum=5, grace_days=42).status == "new"
    assert status(db, minimum=5, grace_days=7).status == "below"


def test_standing_changes_reset_the_notice(db, world):
    set_setting(db, "contribution.minimum", 5)
    db.commit()
    changes = refresh_standings(db, now=NOW)
    assert [(c.old, c.new) for c in changes] == [(None, "below")]
    assert notice(db, world.id).status == "below"
    from enc0re.contribution import dismiss_notice

    dismiss_notice(db, world.id)
    assert notice(db, world.id) is None
    assert refresh_standings(db, now=NOW) == []  # unchanged: stays dismissed
    assert notice(db, world.id) is None
    entry(db, world, 5, days_ago=1)
    refresh_standings(db, now=NOW)
    assert notice(db, world.id) is None  # on track: nothing to show
    set_setting(db, "contribution.minimum", 6)
    refresh_standings(db, now=NOW)
    assert notice(db, world.id).status == "below"  # a new change, a new notice


def test_pending_claims_show_their_value(db, world):
    claim(db, world, media_type="tv", season=1)
    view = member_view(db, world.id, now=NOW)
    [p] = view.pending
    assert (p.value.points, p.value.episodes) == (Decimal("5.0"), 10)
    assert view.summary.active == 0  # not counted


# ---------------------------------------------------------------- API


ROUTES = [
    ("GET", "/api/contribution/me"),
    ("POST", "/api/contribution/notice/dismiss"),
    ("GET", "/api/contribution/members"),
    ("GET", "/api/contribution/members/1"),
    ("POST", "/api/contribution/members/1/adjustments"),
    ("POST", "/api/contribution/members/1/recompute"),
    ("PUT", "/api/contribution/entries/1/points"),
]


@pytest.mark.parametrize("role", ["member", "manager"])
def test_disabled_module_blocks_every_endpoint(client, db, role):
    make_user(db, "someone", role=role)
    login(client, "someone")
    assert client.get("/api/session").json()["contribution_enabled"] is False
    for method, path in ROUTES:
        r = client.request(method, path, json={"points": 1, "reason": "x"})
        assert r.status_code == 404, (method, path, r.text)
        assert r.json()["detail"]["code"] == "module_disabled"


def test_settings_are_for_managers(client, db):
    make_user(db, "ann")
    login(client, "ann")
    assert client.get("/api/contribution/settings").status_code == 403
    assert client.patch("/api/contribution/settings", json={"enabled": True}).status_code == 403


def test_enable_with_backfill_and_views(client, db, world):
    set_setting(db, "contribution.enabled", False)
    db.commit()
    done = claim(db, world, key="res=2160p")
    complete_claim(db, done.id, mode="manual", reason="earlier")
    db.commit()
    claim(db, world, media_type="tv", season=1)
    bob = make_user(db, "bob")
    bob.created_at = NOW - 365 * DAY
    make_user(db, "boss", role="admin")
    db.commit()
    login(client, "boss")

    r = client.get("/api/contribution/settings")
    assert r.json()["enabled"] is False and r.json()["unbackfilled"] == 1
    rules = [
        {"label": "UHD", "match": {"res": "2160p"}, "movie": 2},
        {"label": "Default", "match": {}, "movie": 1, "episode": 0.5},
    ]
    r = client.patch(
        "/api/contribution/settings",
        json={"enabled": True, "backfill": True, "rules": rules, "minimum": 1},
    )
    assert r.status_code == 200, r.text
    assert (r.json()["backfilled"], r.json()["unbackfilled"], r.json()["minimum"]) == (1, 0, 1)
    assert client.get("/api/session").json()["contribution_enabled"] is True

    listing = client.get("/api/contribution/members").json()
    # bob (0, below), boss (0, new: just joined), ann (2, on track)
    assert [(m["username"], m["status"]) for m in listing] == [
        ("bob", "below"),
        ("boss", "new"),
        ("ann", "on_track"),
    ]
    assert [m["username"] for m in client.get("/api/contribution/members?status=below").json()] == [
        "bob"
    ]

    ann = client.get(f"/api/contribution/members/{world.id}").json()
    assert ann["summary"]["active_points"] == 2
    assert ann["entries"][0]["claim"]["variant_label"] == "2160p"
    assert ann["entries"][0]["rule"] == "UHD"
    assert ann["pending"][0]["points"] == 5

    r = client.post(
        f"/api/contribution/members/{bob.id}/adjustments", json={"points": -1.5, "reason": "x"}
    )
    assert r.status_code == 200 and r.json()["summary"]["active_points"] == -1.5
    bad = client.post(
        f"/api/contribution/members/{bob.id}/adjustments", json={"points": 0, "reason": "x"}
    )
    assert bad.status_code == 422

    # A bonus carries its type and may be large; an unknown type is refused.
    r = client.post(
        f"/api/contribution/members/{bob.id}/adjustments",
        json={"points": 5000, "reason": "Cleared the backlog", "category": "bonus"},
    )
    assert r.status_code == 200
    bonus = next(e for e in r.json()["entries"] if e["points"] == 5000)
    assert bonus["category"] == "bonus" and bonus["reason"] == "Cleared the backlog"
    assert bonus["claim"] is None
    assert (
        client.post(
            f"/api/contribution/members/{bob.id}/adjustments",
            json={"points": 1, "reason": "x", "category": "nope"},
        ).status_code
        == 422
    )
    # Take the bonus back out so the rest of the test is unchanged.
    client.post(
        f"/api/contribution/members/{bob.id}/adjustments", json={"points": -5000, "reason": "undo"}
    )

    # Rule changes apply to new entries; recompute applies them on purpose.
    client.patch("/api/contribution/settings", json={"rules": rules[1:]})
    assert (
        client.get(f"/api/contribution/members/{world.id}").json()["summary"]["active_points"] == 2
    )
    r = client.post(f"/api/contribution/members/{world.id}/recompute")
    assert r.json() == {"changed": 1}
    assert (
        client.get(f"/api/contribution/members/{world.id}").json()["summary"]["active_points"] == 1
    )

    r = client.patch("/api/contribution/settings", json={"rules": [rules[0]]})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_rules"


def test_member_view_and_notice(client, db, world):
    set_setting(db, "contribution.minimum", 3)
    db.commit()
    refresh_standings(db)
    db.commit()
    login(client, "ann")
    me = client.get("/api/contribution/me").json()
    assert me["summary"]["status"] == "below"
    assert me["notice"]["status"] == "below"
    assert client.post("/api/contribution/notice/dismiss").status_code == 204
    assert client.get("/api/contribution/me").json()["notice"] is None
    # Members can't see each other's details or the list.
    assert client.get("/api/contribution/members").status_code == 403


def test_read_api_me(client, db, world):
    entry(db, world, 3, days_ago=0)
    login(client, "ann")
    token = client.post("/api/account/tokens", json={"name": "t"}).json()["token"]
    body = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert body["contribution"] == {
        "active_points": 3.0,
        "all_time_points": 3.0,
        "status": "on_track",
    }


def test_deactivated_members_are_left_out(db, world):
    world.is_active = False
    db.commit()
    assert summaries(db) == []
    assert db.scalar(select(func.count()).select_from(User)) == 1


# ---------------------------------------------------------------- member labels


def label(db, member, name, *, min_points=None, exempt=False, visible=True):
    from enc0re.labels import create_label
    from enc0re.models import MemberLabelAssignment

    made = create_label(
        db, name=name, color="#336699", min_points=min_points, exempt=exempt, visible=visible
    )
    db.add(MemberLabelAssignment(user_id=member.id, label_id=made.id))
    db.commit()
    return made


def test_lowest_label_minimum_wins(db, world):
    entry(db, world, 6, days_ago=1)
    label(db, world, "Trial", min_points=10)
    label(db, world, "Encoder", min_points=5)
    label(db, world, "Plain")  # no override: doesn't count
    s = status(db, minimum=20)
    assert (s.minimum, s.status) == (5, "on_track")


def test_no_override_uses_the_site_minimum(db, world):
    entry(db, world, 6, days_ago=1)
    label(db, world, "Plain")
    s = status(db, minimum=8)
    assert (s.minimum, s.status) == (8, "below")


def test_a_label_minimum_applies_without_a_site_minimum(db, world):
    entry(db, world, 2, days_ago=1)
    label(db, world, "Watch", min_points=3, visible=False)  # hidden labels count too
    s = status(db, minimum=None)
    assert (s.minimum, s.status) == (3, "below")


def test_exempt_beats_every_minimum(db, world):
    label(db, world, "Trial", min_points=10)
    label(db, world, "Retired", exempt=True)
    s = status(db, minimum=5)
    assert (s.exempt, s.minimum, s.status) == (True, None, "on_track")
    assert s.active == 0  # still earns and shows points


def test_a_label_change_resets_the_notice(db, world):
    from enc0re.contribution import dismiss_notice
    from enc0re.labels import update_label

    entry(db, world, 6, days_ago=1)
    set_setting(db, "contribution.minimum", 5)
    trial = label(db, world, "Trial")
    refresh_standings(db, now=NOW)
    assert notice(db, world.id) is None  # on track at 5
    update_label(db, trial, min_points=10)
    db.commit()
    assert [(c.old, c.new) for c in refresh_standings(db, now=NOW)] == [("on_track", "below")]
    assert notice(db, world.id).status == "below"
    dismiss_notice(db, world.id)
    update_label(db, trial, exempt=True)
    db.commit()
    refresh_standings(db, now=NOW)
    assert notice(db, world.id) is None  # exempt: on track, no notice


def test_api_shows_each_members_minimum(client, db, world):
    make_user(db, "boss", role="manager")
    set_setting(db, "contribution.minimum", 4)
    label(db, world, "Trial", min_points=9)
    db.commit()
    login(client, "boss")
    rows = {m["username"]: m for m in client.get("/api/contribution/members").json()}
    assert (rows["ann"]["minimum"], rows["ann"]["exempt"]) == (9, False)
    assert rows["boss"]["minimum"] == 4
    detail = client.get(f"/api/contribution/members/{world.id}").json()
    assert detail["minimum"] == 9
