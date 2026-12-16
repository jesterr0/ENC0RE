"""Tracker requests: matching tracker requests and marking the ones a release covers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from enc0re.matching import requests as rm
from enc0re.matching.apply import process_sighting
from enc0re.models import CatalogSeason, CatalogTitle, Release, Sighting, TrackerRequest
from enc0re.settings import set_setting
from tests.test_completion import source

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}


@pytest.fixture
def world(db):
    db.add_all(
        [
            CatalogTitle(media_type="tv", tmdb_id=1399, title="Show", imdb_id="tt0944947"),
            CatalogTitle(media_type="movie", tmdb_id=603, title="Movie", imdb_id="tt0133093"),
            CatalogSeason(series_id=1399, season_number=1),
            CatalogSeason(series_id=1399, season_number=2),
        ]
    )
    set_setting(db, "matching.group_tags", ["GRP"])
    db.commit()
    return source(db)


def request(db, src, name, ids=MOVIE, *, n=1, status="open", hours=0, evidence=None, **over):
    r = TrackerRequest(
        source_id=src.id,
        source_item_id=f"req-{n}",
        name=name,
        requested_at=T0 + timedelta(hours=hours),
        status=status,
        external_ids=ids,
        evidence=evidence or {},
        **over,
    )
    db.add(r)
    db.commit()
    return r


def match(db, req) -> TrackerRequest:
    assert rm.process_request(db, req.id) is not None
    db.commit()
    db.expire_all()
    return db.get(TrackerRequest, req.id)


def unit(r: TrackerRequest):
    return (r.media_type, r.tmdb_id, r.season_number, r.episode_number, r.variant_key)


# ---------------------------------------------------------------- matching


def test_a_named_variant(db, world):
    r = match(db, request(db, world, "Movie 1999 2160p"))
    assert (r.match_status, r.match_reason) == ("matched", "variant")
    assert unit(r) == ("movie", 603, None, None, "res=2160p")
    assert r.parsed["attributes"]["res"] == ["2160p"]


def test_no_variant_in_the_name_is_the_whole_title(db, world):
    r = match(db, request(db, world, "Movie 1999"))
    assert (r.match_status, r.match_reason) == ("matched", "whole_unit")
    assert unit(r) == ("movie", 603, None, None, None)


def test_layered_values_are_the_whole_title(db, world):
    from enc0re.variants import AttributeDef, ProfileDef, ValueDef, apply_profile

    dr = AttributeDef(
        key="dr",
        label="Dynamic range",
        default="sdr",
        values=[
            ValueDef(key="sdr", label="SDR"),
            ValueDef(key="hdr10", label="HDR10"),
            ValueDef(key="dv", label="Dolby Vision", carries=["hdr10"]),
        ],
    )
    res = AttributeDef(key="res", label="Resolution", values=[ValueDef(key="2160p", label="2160p")])
    apply_profile(
        db,
        ProfileDef(
            attributes=[res, dr],
            variants=[{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}],
        ),
        None,
    )
    db.commit()
    r = match(
        db, request(db, world, "Movie 1999 2160p", evidence={"dynamic_range": ["dv", "hdr10"]})
    )
    assert (r.match_reason, r.variant_key) == ("whole_unit", None)


def test_several_variants_are_the_whole_title(db, world):
    r = match(db, request(db, world, "Movie 1999", evidence={"resolution": ["1080p", "2160p"]}))
    assert (r.match_reason, r.variant_key) == ("whole_unit", None)


def test_adapter_evidence_picks_the_variant(db, world):
    r = match(db, request(db, world, "Movie 1999", evidence={"resolution": "1080p"}))
    assert r.variant_key == "res=1080p"


def test_imdb_id_through_the_catalog(db, world):
    r = match(db, request(db, world, "Movie 1999 1080p", {"imdb": "tt0133093"}))
    assert unit(r) == ("movie", 603, None, None, "res=1080p")


def test_a_season(db, world):
    r = match(db, request(db, world, "Show S02 2160p", SHOW))
    assert unit(r) == ("tv", 1399, 2, None, "res=2160p")


def test_an_episode_counts_for_its_season(db, world):
    r = match(db, request(db, world, "Show S01E05 1080p", SHOW))
    assert (r.match_status, unit(r)) == ("matched", ("tv", 1399, 1, 5, "res=1080p"))


def test_the_group_tag_is_not_needed(db, world):
    set_setting(db, "matching.group_tags", [])
    db.commit()
    assert match(db, request(db, world, "Movie 1999 1080p")).match_status == "matched"


@pytest.mark.parametrize(
    ("name", "ids", "reason"),
    [
        ("Movie 1999", {}, "no_external_ids"),
        ("Movie 1999", {"tvdb": 12}, "no_external_ids"),
        ("Movie 1999", {"imdb": "tt9999999"}, "unknown_title"),
        ("Movie 1999", {**MOVIE, "imdb": "tt0944947"}, "conflicting_ids"),
        ("Show S01-S02 2160p", SHOW, "multi_season"),
        ("Show 2160p", SHOW, "unknown_scope"),
        ("Movie S01 1080p", MOVIE, "scope_conflict"),
        ("Movie 1999 720p", MOVIE, "variant_not_claimable"),
    ],
)
def test_review_reasons(db, world, name, ids, reason):
    r = match(db, request(db, world, name, ids))
    assert (r.match_status, r.match_reason) == ("unresolved", reason)
    assert unit(r) == (None, None, None, None, None)
    assert r.parsed is not None


def test_a_manager_set_title_is_used_first(db, world):
    r = match(
        db,
        request(
            db,
            world,
            "Some other name 2160p",
            {},
            title_set={"media_type": "movie", "tmdb_id": 603},
        ),
    )
    assert unit(r) == ("movie", 603, None, None, "res=2160p")
    # It beats the IDs the source sent, and its season stands in for a missing marker.
    r = match(
        db,
        request(
            db,
            world,
            "Show 2160p",
            MOVIE,
            n=2,
            title_set={"media_type": "tv", "tmdb_id": 1399, "season_number": 2},
        ),
    )
    assert unit(r) == ("tv", 1399, 2, None, "res=2160p")


def test_a_title_not_in_the_catalog_is_not_matched(db, world):
    r = match(
        db, request(db, world, "Movie", {}, title_set={"media_type": "movie", "tmdb_id": 999999})
    )
    assert (r.match_status, r.match_reason) == ("unresolved", "unknown_title")


def test_process_pending_requests_and_failures(db, world, monkeypatch):
    good = request(db, world, "Movie 1999 2160p", n=1)
    bad = request(db, world, "Movie 1999 1080p", n=2)
    withdrawn = request(db, world, "Movie 1999", n=3, withdrawn_at=T0)

    real = rm.process_request

    def flaky(session, rid):
        if rid == bad.id:
            raise RuntimeError("database hiccup")
        return real(session, rid)

    monkeypatch.setattr(rm, "process_request", flaky)
    assert rm.process_pending_requests() == {"variant": 1, "failed": 1}
    db.expire_all()
    assert db.get(TrackerRequest, good.id).match_status == "matched"
    assert db.get(TrackerRequest, withdrawn.id).match_status == "pending"  # never matched
    failed = db.get(TrackerRequest, bad.id)
    assert (failed.match_status, failed.attempts) == ("pending", 1)
    assert "database hiccup" in failed.last_error
    # Not due until the backoff passes.
    assert rm.process_pending_requests() == {}
    for _ in range(rm.MAX_ATTEMPTS - 1):
        db.execute(text("UPDATE tracker_request SET next_attempt_at = now()"))
        db.commit()
        rm.process_pending_requests()
    db.expire_all()
    failed = db.get(TrackerRequest, bad.id)
    assert (failed.match_status, failed.match_reason) == ("unresolved", "error")


def test_requeue_matches_live_requests_again_but_keeps_dismissals(db, world):
    a = match(db, request(db, world, "Movie 1999 2160p", n=1))
    b = request(db, world, "Movie 1999", n=2, match_status="dismissed")
    c = request(db, world, "Movie 1999", n=3, withdrawn_at=T0, match_status="matched")
    assert rm.requeue_requests(db) == 1
    db.commit()
    db.expire_all()
    assert db.get(TrackerRequest, a.id).match_status == "pending"
    assert db.get(TrackerRequest, b.id).match_status == "dismissed"
    assert db.get(TrackerRequest, c.id).match_status == "matched"


# ---------------------------------------------------------------- fulfilment


def release(db, name="Movie.1999.2160p.WEB-DL-GRP", hours=24, ids=MOVIE, n=1) -> int:
    """A release recorded through the real matching path, with a sighting holding it."""
    src = db.scalar(select(Sighting.source_id).limit(1)) or source(db, "other").id
    s = Sighting(
        source_id=src,
        source_item_id=f"rel-{n}",
        raw_name=name,
        published_at=T0 + timedelta(hours=hours),
        external_ids=ids,
    )
    db.add(s)
    db.commit()
    process_sighting(db, s.id)
    db.commit()
    return db.get(Sighting, s.id).release_id


def refresh(db) -> tuple[int, int]:
    result = rm.refresh_fulfilment(db)
    db.commit()
    db.expire_all()
    return result


def state(db, req):
    r = db.get(TrackerRequest, req.id)
    return r.fulfilled_release_id, r.fulfilled_at


def test_a_later_release_fulfils_once(db, world):
    req = match(db, request(db, world, "Movie 1999 2160p"))
    assert refresh(db) == (0, 0)
    first = release(db, n=1)
    assert refresh(db) == (0, 1)
    assert state(db, req)[0] == first
    marked = state(db, req)[1]
    # A second release, or another pass, changes nothing: the first stays recorded.
    release(db, "Movie.1999.2160p.REPACK.WEB-DL-GRP", hours=48, n=2)
    assert refresh(db) == (0, 0)
    assert state(db, req) == (first, marked)


def test_an_earlier_release_does_not(db, world):
    req = match(db, request(db, world, "Movie 1999 2160p", hours=24))
    release(db, hours=0)
    assert refresh(db) == (0, 0)
    assert state(db, req)[0] is None


def test_the_matching_tolerance_widens_the_window(db, world):
    set_setting(db, "matching.tolerance_hours", 6)
    db.commit()
    req = match(db, request(db, world, "Movie 1999 2160p", hours=24))
    release(db, hours=20)  # 4 h before the request: inside the tolerance
    assert refresh(db) == (0, 1)
    assert state(db, req)[0] is not None


def test_another_variant_does_not_but_a_whole_title_request_takes_any(db, world):
    specific = match(db, request(db, world, "Movie 1999 1080p", n=1))
    whole = match(db, request(db, world, "Movie 1999", n=2))
    other_movie = match(db, request(db, world, "Movie 1999 2160p", n=3, status="open"))
    rel = release(db, "Movie.1999.2160p.WEB-DL-GRP")
    refresh(db)
    assert state(db, specific)[0] is None
    assert state(db, whole)[0] == rel
    assert state(db, other_movie)[0] == rel


def test_a_season_request_needs_that_season(db, world):
    s1 = match(db, request(db, world, "Show S01 2160p", SHOW, n=1))
    s2 = match(db, request(db, world, "Show S02 2160p", SHOW, n=2))
    ep = match(db, request(db, world, "Show S01E03 2160p", SHOW, n=3))
    rel = release(db, "Show.S01.2160p.WEB-DL-GRP", ids=SHOW)
    refresh(db)
    assert state(db, s1)[0] == rel
    assert state(db, s2)[0] is None
    assert state(db, ep)[0] == rel  # an episode request counts for its season


def test_a_withdrawn_release_clears_the_mark_and_the_next_one_sets_it(db, world):
    req = match(db, request(db, world, "Movie 1999 2160p"))
    first = release(db, n=1)
    refresh(db)
    assert state(db, req)[0] == first

    db.execute(text("UPDATE sighting SET withdrawn_at = now() WHERE release_id = :r"), {"r": first})
    db.commit()
    assert refresh(db) == (1, 0)
    assert state(db, req) == (None, None)

    second = release(db, "Movie.1999.2160p.Other.WEB-DL-GRP", hours=30, n=2)
    assert refresh(db) == (0, 1)
    assert state(db, req)[0] == second


def test_a_rematch_to_another_unit_clears_the_mark(db, world):
    req = match(db, request(db, world, "Movie 1999 2160p"))
    release(db)
    refresh(db)
    assert state(db, req)[0] is not None
    db.execute(
        text("UPDATE tracker_request SET match_status = 'pending', name = 'Movie 1999 1080p'")
    )
    db.commit()
    match(db, req)
    assert refresh(db) == (1, 0)
    assert state(db, req)[0] is None


def test_withdrawn_dismissed_and_unmatched_requests_are_left_alone(db, world):
    gone = match(db, request(db, world, "Movie 1999 2160p", n=1))
    db.execute(text("UPDATE tracker_request SET withdrawn_at = now()"))
    unmatched = request(db, world, "Movie 1999 2160p", n=2)
    release(db)
    db.commit()
    assert refresh(db) == (0, 0)
    assert state(db, gone)[0] is None
    assert state(db, unmatched)[0] is None


def test_the_tracker_status_does_not_change_the_mark(db, world):
    # Whether it is "open" is the tracker's status AND no mark; the mark itself
    # follows releases only.
    req = match(db, request(db, world, "Movie 1999 2160p", status="filled"))
    rel = release(db)
    refresh(db)
    assert state(db, req)[0] == rel
    assert db.scalar(select(Release.id)) == rel
