"""Milestone 3.4: matching decisions (table-driven)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from enc0re.matching.match import REASONS, Facts, decide, name_key
from enc0re.models import CatalogSeason, CatalogTitle, Claim, Release, ReleaseSource, Sighting
from enc0re.settings import set_setting
from enc0re.variants import AttributeDef, ProfileDef, QualifierDef, ValueDef, apply_profile
from tests.conftest import make_user

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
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
    ann = make_user(db, "ann")
    season = Claim(
        member_id=ann.id,
        media_type="tv",
        tmdb_id=1399,
        season_number=1,
        variant_key="res=2160p",
        title_snapshot="Show",
        created_at=T0,
    )
    movie = Claim(
        member_id=ann.id,
        media_type="movie",
        tmdb_id=603,
        variant_key="res=1080p",
        title_snapshot="Movie",
        created_at=T0,
    )
    db.add_all([season, movie])
    set_setting(db, "matching.group_tags", ["GRP", "Other-Tag"])
    # These tests cover the window; the default is 0.
    set_setting(db, "matching.tolerance_hours", 6)
    db.commit()
    return {"season": season.id, "movie": movie.id}


def facts(name, ids=SHOW, *, hours=24, mode="trusted", evidence=None) -> Facts:
    return Facts(
        raw_name=name,
        published_at=T0 + timedelta(hours=hours),
        external_ids=ids,
        evidence=evidence or {},
        mode=mode,
    )


PACK = "Show.S01.2160p.WEB-DL.DV-GRP"

# (case id, facts, status, reason, claim)
# fmt: off
CASES = [
    ("season pack", facts(PACK), "matched", "completed", "season"),
    ("group is case-insensitive", facts("Show.S01.2160p.WEB-DL-grp"), "matched", "completed", "season"),
    ("hyphenated group", facts("Show.S01.2160p.WEB-DL-Other-Tag"), "matched", "completed", "season"),
    ("movie", facts("Movie.1999.1080p.BluRay-GRP", MOVIE), "matched", "completed", "movie"),
    ("imdb only", facts(PACK, {"imdb": "tt0944947"}), "matched", "completed", "season"),
    ("adapter fixes scope", facts("Show.S01E01.2160p-GRP", evidence={"scope": "season", "season": 1}),
     "matched", "completed", "season"),
    ("adapter supplies group", facts("Show.S01.2160p.WEB", evidence={"group": "GRP"}),
     "matched", "completed", "season"),
    # chronology (tolerance 6 h)
    ("7 h after", facts(PACK, hours=7), "matched", "completed", "season"),
    ("3 h after", facts(PACK, hours=3), "unresolved", "tolerance_window", "season"),
    ("exactly 6 h after", facts(PACK, hours=6), "unresolved", "tolerance_window", "season"),
    ("3 h before", facts(PACK, hours=-3), "unresolved", "tolerance_window", "season"),
    ("7 h before", facts(PACK, hours=-7), "matched", "predates_claim", None),
    # never completes
    ("episode", facts("Show.S01E05.2160p.WEB-DL-GRP"), "ignored", "episode", None),
    ("untrusted", facts(PACK, mode="review"), "unresolved", "untrusted_source", "season"),
    ("untrusted, unclaimed", facts("Show.S02.2160p.WEB-DL-GRP", mode="review"),
     "unresolved", "untrusted_source", None),
    # observe-only: never completes, never asks for review
    ("observe", facts(PACK, mode="observe"), "matched", "observed_only", "season"),
    ("observe in the window", facts(PACK, hours=3, mode="observe"), "matched", "observed_only", "season"),
    ("observe before the claim", facts(PACK, hours=-7, mode="observe"), "matched", "predates_claim", None),
    ("observe, unclaimed", facts("Show.S02.2160p.WEB-DL-GRP", mode="observe"),
     "matched", "no_active_claim", None),
    ("observe, no group", facts("Show.S01.2160p.WEB-DL", mode="observe"), "ignored", "no_group", None),
    ("observe, ambiguous", facts(PACK, evidence={"resolution": ["1080p", "2160p"]}, mode="observe"),
     "ignored", "ambiguous_variant", None),
    ("observe, other group", facts("Show.S01.2160p.WEB-DL-NOPE", mode="observe"),
     "ignored", "not_our_group", None),
    ("other group", facts("Show.S01.2160p.WEB-DL-NOPE"), "ignored", "not_our_group", None),
    ("no group", facts("Show.S01.2160p.WEB-DL"), "unresolved", "no_group", None),
    ("720p", facts("Show.S01.720p.WEB-DL-GRP"), "ignored", "variant_not_claimable", None),
    ("no resolution", facts("Show.S01.WEB-DL-GRP"), "unresolved", "missing_evidence", None),
    ("two resolutions", facts(PACK, evidence={"resolution": ["1080p", "2160p"]}),
     "unresolved", "ambiguous_variant", None),
    ("unclaimed season", facts("Show.S02.2160p.WEB-DL-GRP"), "matched", "no_active_claim", None),
    ("unclaimed variant", facts("Show.S01.1080p.WEB-DL-GRP"), "matched", "no_active_claim", None),
    ("several seasons", facts("Show.S01-S02.2160p.WEB-DL-GRP"), "unresolved", "multi_season", None),
    ("no season marker", facts("Show.2160p.WEB-DL-GRP"), "unresolved", "unknown_scope", None),
    ("movie with a season", facts("Movie.S01.1080p-GRP", MOVIE), "unresolved", "scope_conflict", None),
    ("series said movie", facts(PACK, evidence={"scope": "movie"}), "unresolved", "scope_conflict", None),
    # identity
    ("no ids", facts(PACK, {}), "unresolved", "no_external_ids", None),
    ("tvdb only", facts(PACK, {"tvdb": 121361}), "unresolved", "no_external_ids", None),
    ("unknown imdb", facts(PACK, {"imdb": "tt9999999"}), "unresolved", "unknown_title", None),
    ("ids disagree", facts(PACK, {**SHOW, "imdb": "tt0133093"}), "unresolved", "conflicting_ids", None),
]
# fmt: on


@pytest.mark.parametrize(
    ("f", "status", "reason", "claim"), [c[1:] for c in CASES], ids=[c[0] for c in CASES]
)
def test_decide(db, world, f, status, reason, claim):
    d = decide(db, f)
    assert (d.status, d.reason) == (status, reason), d.message
    assert d.claim_id == (world[claim] if claim else None)
    assert d.complete == (reason == "completed")
    assert reason in REASONS


def test_unit_and_title(db, world):
    d = decide(db, facts(PACK))
    assert (d.unit.media_type, d.unit.tmdb_id, d.unit.season_number, d.unit.variant_key) == (
        "tv",
        1399,
        1,
        "res=2160p",
    )
    assert d.title == "Show"
    assert d.name_key == "show.s01.2160p.web-dl.dv-grp"
    assert d.evidence.attributes["dr"] == ["dv"]


def test_group_tags_unset(db, world):
    set_setting(db, "matching.group_tags", [])
    assert decide(db, facts(PACK)).reason == "group_tags_unset"


def test_tolerance_is_a_setting(db, world):
    set_setting(db, "matching.tolerance_hours", 1)
    assert decide(db, facts(PACK, hours=2)).reason == "completed"
    assert decide(db, facts(PACK, hours=-2)).reason == "predates_claim"


def test_disabled_scope_is_ignored(db, world):
    set_setting(db, "claims.scopes", ["season"])
    d = decide(db, facts("Movie.1999.1080p.BluRay-GRP", MOVIE))
    assert (d.status, d.reason) == ("ignored", "scope_disabled")


def _bind_elsewhere(db, status: str) -> None:
    """PACK's name on season 2, held by a sighting in `status`."""
    release = Release(
        media_type="tv",
        tmdb_id=1399,
        season_number=2,
        variant_key="res=2160p",
        title_snapshot="Show",
        name="x",
        name_key=name_key(PACK),
    )
    src = ReleaseSource(name="s", label="S", token_hash="h")
    db.add_all([release, src])
    db.flush()
    db.add(
        Sighting(
            source_id=src.id,
            source_item_id="1",
            raw_name=PACK,
            published_at=T0,
            match_status=status,
            release_id=release.id,
        )
    )
    db.commit()


def test_release_name_bound_to_other_work(db, world):
    _bind_elsewhere(db, "matched")
    d = decide(db, facts(PACK))
    assert d.reason == "release_conflict" and not d.move_release


def test_release_waiting_for_rematch_can_move(db, world):
    _bind_elsewhere(db, "pending")
    d = decide(db, facts(PACK))
    assert d.reason == "completed" and d.move_release


def test_same_release_name_joins_it(db, world):
    db.add(
        Release(
            media_type="tv",
            tmdb_id=1399,
            season_number=1,
            variant_key="res=2160p",
            title_snapshot="Show",
            name=PACK,
            name_key=name_key(PACK),
        )
    )
    db.commit()
    d = decide(db, facts("show s01 2160p web-dl dv-grp.mkv"))
    assert d.reason == "completed" and d.release_id is not None


@pytest.fixture
def cut_profile(db, world):
    """res x cut, with theatrical as the cut assumed when a name says nothing."""
    profile = ProfileDef(
        attributes=[
            AttributeDef(
                key="res",
                label="Resolution",
                values=[
                    ValueDef(key="1080p", label="1080p"),
                    ValueDef(key="2160p", label="2160p"),
                ],
            ),
            AttributeDef(
                key="cut",
                label="Cut",
                default="theatrical",
                values=[
                    ValueDef(key="theatrical", label="Theatrical"),
                    ValueDef(key="extended", label="Extended"),
                    ValueDef(key="directors", label="Director's"),
                ],
            ),
        ],
        variants=[
            {"res": r, "cut": c}
            for r in ("1080p", "2160p")
            for c in ("theatrical", "extended", "directors")
        ],
    )
    apply_profile(db, profile, None)
    db.commit()


def test_plain_name_takes_the_default_cut(db, cut_profile, world):
    d = decide(db, facts("Movie.1999.1080p.BluRay-GRP", MOVIE))
    assert d.reason == "completed"
    assert d.unit.variant_key == "cut=theatrical|res=1080p"


def test_several_cuts_go_to_review(db, cut_profile, world):
    d = decide(db, facts("Movie.1999.Extended.Directors.Cut.1080p.BluRay-GRP", MOVIE))
    assert (d.status, d.reason) == ("unresolved", "ambiguous_variant")
    assert "Extended" in d.message and "Director's" in d.message


def test_other_cut_does_not_complete(db, cut_profile, world):
    d = decide(db, facts("Movie.1999.Extended.1080p.BluRay-GRP", MOVIE))
    assert d.reason == "no_active_claim"
    assert d.unit.variant_key == "cut=extended|res=1080p"


def test_attribute_without_default_is_missing_evidence(db, world):
    profile = ProfileDef(
        attributes=[
            AttributeDef(
                key="res", label="Resolution", values=[ValueDef(key="2160p", label="2160p")]
            ),
            AttributeDef(
                key="dr",
                label="Dynamic range",
                values=[
                    ValueDef(key="sdr", label="SDR"),
                    ValueDef(key="dv", label="DV"),
                ],
            ),
        ],
        variants=[{"res": "2160p", "dr": "sdr"}, {"res": "2160p", "dr": "dv"}],
    )
    apply_profile(db, profile, None)
    db.commit()
    d = decide(db, facts("Show.S01.2160p.WEB-DL-GRP"))
    assert (d.reason, d.detail) == ("missing_evidence", "Missing: Dynamic range.")
    assert decide(db, facts(PACK)).unit.variant_key == "dr=dv|res=2160p"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Show.S01.2160p.WEB-DL-GRP", "show s01 2160p web-dl-grp"),
        ("Show.S01.2160p.WEB-DL-GRP.mkv", "Show_S01_2160p_WEB-DL-GRP"),
        ("Show.S01.2160p.WEB-DL-GRP [site]", "Show.S01.2160p.WEB-DL-GRP"),
    ],
)
def test_name_key(a, b):
    assert name_key(a) == name_key(b)


@pytest.mark.parametrize(
    ("title", "name", "variant"),
    [
        ("Hunting Season", "Hunting.Season.2025.1080p.BluRay-GRP", "res=1080p"),
        ("Season 2", "Season.2.2019.1080p.BluRay-GRP", "res=1080p"),
    ],
)
def test_catalog_title_is_not_read_for_tags(db, world, title, name, variant):
    db.add(CatalogTitle(media_type="movie", tmdb_id=77, title=title))
    db.commit()
    d = decide(db, facts(name, {"tmdb": {"media_type": "movie", "id": 77}}))
    assert d.reason == "no_active_claim", d.message
    assert d.unit.variant_key == variant


DR = AttributeDef(
    key="dr",
    label="Dynamic range",
    default="sdr",
    values=[
        ValueDef(key="sdr", label="SDR"),
        ValueDef(key="hdr10", label="HDR10"),
        ValueDef(key="hdr10plus", label="HDR10+", carries=["hdr10"]),
        ValueDef(key="dv", label="Dolby Vision", carries=["hdr10"]),
        ValueDef(key="dv-hdr10plus", label="Dolby Vision / HDR10+", carries=["dv", "hdr10plus"]),
        ValueDef(key="hlg", label="HLG"),
    ],
)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"dv", "hdr10"}, {"hdr10"}),
        ({"dv-hdr10plus", "hdr10"}, {"hdr10"}),  # carried through dv
        ({"dv-hdr10plus", "dv"}, {"dv"}),
        ({"dv-hdr10plus", "dv", "hdr10"}, {"hdr10"}),
        ({"dv"}, {"dv"}),
        # neither carries the other: still ambiguous
        ({"dv", "hdr10plus"}, {"dv", "hdr10plus"}),
        ({"dv", "hlg"}, {"dv", "hlg"}),
        ({"sdr", "hdr10"}, {"sdr", "hdr10"}),
    ],
)
def test_carried_value_resolves_a_list(values, expected):
    from enc0re.matching.match import _base_value

    assert _base_value(DR, values) == expected


def test_dv_file_on_an_hdr_name_matches_hdr10(db, world):
    profile = ProfileDef(
        attributes=[
            AttributeDef(
                key="res", label="Resolution", values=[ValueDef(key="2160p", label="2160p")]
            ),
            DR,
        ],
        variants=[{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}],
    )
    apply_profile(db, profile, None)
    db.commit()
    d = decide(
        db,
        facts(
            "Movie.1999.2160p.BluRay.HDR.x265-GRP",
            MOVIE,
            evidence={"dynamic_range": ["dv", "hdr10"]},
        ),
    )
    assert d.unit.variant_key == "dr=hdr10|res=2160p"


DV_HDR_NAME = "Movie.1999.2160p.BluRay.HDR.x265-GRP"


def _layered_profile(db):
    profile = ProfileDef(
        attributes=[
            AttributeDef(
                key="res", label="Resolution", values=[ValueDef(key="2160p", label="2160p")]
            ),
            DR,
        ],
        variants=[{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}],
    )
    apply_profile(db, profile, None)


def test_a_layered_release_completes_the_claim_that_waits_for_it(db, world):
    _layered_profile(db)
    db.query(Claim).filter(Claim.id == world["movie"]).update({"variant_key": "dr=dv|res=2160p"})
    db.commit()
    d = decide(db, facts(DV_HDR_NAME, MOVIE, evidence={"dynamic_range": ["dv", "hdr10"]}))
    assert (d.reason, d.unit.variant_key) == ("completed", "dr=dv|res=2160p")


def test_a_layered_release_keeps_the_variant_it_was_recorded_with(db, world):
    _layered_profile(db)
    db.add(
        Release(
            media_type="movie",
            tmdb_id=603,
            season_number=None,
            variant_key="dr=dv|res=2160p",
            title_snapshot="Movie",
            name=DV_HDR_NAME,
            name_key=name_key(DV_HDR_NAME),
            group_tag="GRP",
            published_at=T0,
        )
    )
    db.commit()
    d = decide(db, facts(DV_HDR_NAME, MOVIE, evidence={"dynamic_range": ["dv", "hdr10"]}))
    assert d.unit.variant_key == "dr=dv|res=2160p" and not d.move_release


def test_resolved_title_and_season_win_over_ids_and_name(db, world):
    d = decide(
        db,
        Facts(
            raw_name="Show.2160p.WEB-DL-GRP",
            published_at=T0 + timedelta(hours=24),
            external_ids={},
            mode="trusted",
            resolved={"title": {"media_type": "tv", "tmdb_id": 1399}, "season": 1},
        ),
    )
    assert (d.reason, d.unit.season_number) == ("completed", 1)
    d = decide(
        db,
        Facts(
            raw_name="Movie.S01.1080p.BluRay-GRP",
            published_at=T0 + timedelta(hours=24),
            external_ids=SHOW,
            mode="trusted",
            resolved={"title": {"media_type": "movie", "tmdb_id": 603}},
        ),
    )
    assert (d.reason, d.unit.media_type) == ("completed", "movie")


def test_carries_must_name_other_values_without_cycles():
    with pytest.raises(ValueError, match="only carry other values"):
        AttributeDef(key="dr", label="DR", values=[ValueDef(key="dv", label="DV", carries=["x"])])
    with pytest.raises(ValueError, match="carries itself"):
        AttributeDef(
            key="dr",
            label="DR",
            values=[
                ValueDef(key="a", label="A", carries=["b"]),
                ValueDef(key="b", label="B", carries=["a"]),
            ],
        )
    with pytest.raises(ValueError, match="qualifier"):
        QualifierDef(
            key="cut",
            label="Cut",
            values=[ValueDef(key="a", label="A", carries=["b"]), ValueDef(key="b", label="B")],
        )


def _hdr_release_held(db, *, completed: bool = False) -> None:
    """DV_HDR_NAME recorded as HDR10 by a matched sighting (and a completed claim)."""
    _layered_profile(db)
    release = Release(
        media_type="movie",
        tmdb_id=603,
        variant_key="dr=hdr10|res=2160p",
        title_snapshot="Movie",
        name=DV_HDR_NAME,
        name_key=name_key(DV_HDR_NAME),
        group_tag="GRP",
        published_at=T0,
    )
    src = ReleaseSource(name="s", label="S", token_hash="h")
    db.add_all([release, src])
    db.flush()
    db.add(
        Sighting(
            source_id=src.id,
            source_item_id="1",
            raw_name=DV_HDR_NAME,
            published_at=T0,
            match_status="matched",
            release_id=release.id,
        )
    )
    if completed:
        db.query(Claim).filter(Claim.id == world_movie(db)).update(
            {"state": "completed", "completed_release_id": release.id}
        )
    db.commit()


def world_movie(db) -> int:
    return db.query(Claim.id).filter(Claim.media_type == "movie").scalar()


def test_a_more_specific_reading_moves_a_layered_release_up(db, world):
    _hdr_release_held(db)
    d = decide(db, facts(DV_HDR_NAME, MOVIE, evidence={"dynamic_range": "dv"}))
    assert (d.unit.variant_key, d.move_release) == ("dr=dv|res=2160p", True)
    assert d.reason != "release_conflict"


def test_a_more_specific_reading_joins_a_release_that_completed_a_claim(db, world):
    _hdr_release_held(db, completed=True)
    d = decide(db, facts(DV_HDR_NAME, MOVIE, evidence={"dynamic_range": "dv"}))
    assert (d.unit.variant_key, d.move_release) == ("dr=hdr10|res=2160p", False)
    assert d.reason != "release_conflict"


def test_a_resolution_the_profile_lost_goes_back_to_review(db, world):
    d = decide(
        db,
        Facts(
            raw_name=PACK,
            published_at=T0 + timedelta(hours=24),
            external_ids=SHOW,
            mode="trusted",
            resolved={"attributes": {"res": "720p"}},
        ),
    )
    assert (d.status, d.reason) == ("unresolved", "stale_resolution")
    assert "720p" in d.message
