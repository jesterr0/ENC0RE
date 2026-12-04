"""Milestone 3.3: the default release-name parser (table-driven)."""

import pytest

from enc0re.matching.parser import Evidence, evidence_for, parse
from enc0re.variants import QualifierDef, QualifierValueDef

# (raw name, group, scope, season, episode, attributes)
# fmt: off
CASES = [
    # Season packs
    ("Show.S01.2160p.WEB-DL.DV-GRP", "GRP", "season", 1, None,
     {"res": ["2160p"], "dr": ["dv"], "source": ["webdl"]}),
    ("Show.Name.S02.1080p.BluRay.x264-GRP", "GRP", "season", 2, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Show Name S03 2160p WEB-DL DDP5.1 HDR10+ HEVC-GRP", "GRP", "season", 3, None,
     {"res": ["2160p"], "dr": ["hdr10plus"], "source": ["webdl"]}),
    ("Show.Name.Season.4.1080p.AMZN.WEB-DL-GRP", "GRP", "season", 4, None,
     {"res": ["1080p"], "source": ["webdl"]}),
    ("Show_Name_S05_COMPLETE_720p_HDTV_x264-GRP", "GRP", "season", 5, None,
     {"res": ["720p"], "source": ["hdtv"]}),
    ("Show.Name.S10.2160p.UHD.BluRay.REMUX.DV.HDR.HEVC-GRP", "GRP", "season", 10, None,
     {"res": ["2160p"], "dr": ["dv", "hdr"], "source": ["remux"]}),
    ("show.name.s01.1080p.web.h264-grp[rartv]", "grp", "season", 1, None,
     {"res": ["1080p"], "source": ["webdl"]}),
    # Episodes (never a season pack)
    ("Show.S01E05.2160p.WEB-DL.DV-GRP", "GRP", "episode", 1, 5,
     {"res": ["2160p"], "dr": ["dv"], "source": ["webdl"]}),
    ("Show.S01E01E02.1080p.WEB.h264-GRP", "GRP", "episode", 1, 1,
     {"res": ["1080p"], "source": ["webdl"]}),
    ("Show.Name.1x05.720p.HDTV-GRP", "GRP", "episode", 1, 5,
     {"res": ["720p"], "source": ["hdtv"]}),
    ("Daily.Show.2026.12.01.1080p.WEB.h264-GRP", "GRP", "episode", None, None,
     {"res": ["1080p"], "source": ["webdl"]}),
    ("Show.S02E10.1080p.WEBRip.x264-GRP.mkv", "GRP", "episode", 2, 10,
     {"res": ["1080p"], "source": ["webrip"]}),
    # Several seasons
    ("Show.S01-S03.1080p.BluRay.x264-GRP", "GRP", "multi_season", None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Show.S01S02.2160p.WEB-DL-GRP", "GRP", "multi_season", None, None,
     {"res": ["2160p"], "source": ["webdl"]}),
    ("Show.Complete.Series.1080p.BluRay-GRP", "GRP", "multi_season", None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Show.Seasons.1-4.720p.WEB-DL-GRP", "GRP", "multi_season", None, None,
     {"res": ["720p"], "source": ["webdl"]}),
    # Movies: no season marker, so the scope is left unknown
    ("Movie.Title.2019.2160p.UHD.BluRay.x265.HDR-GRP", "GRP", None, None, None,
     {"res": ["2160p"], "dr": ["hdr"], "source": ["bluray"]}),
    ("Movie Title 2019 Extended Cut 1080p BluRay x264-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "cut": ["extended"], "source": ["bluray"]}),
    ("Movie.Title.2001.Directors.Cut.2160p.WEB-DL.DoVi-GRP", "GRP", None, None, None,
     {"res": ["2160p"], "dr": ["dv"], "cut": ["directors"], "source": ["webdl"]}),
    ("Movie.Title.1999.Director's.Cut.1080p.BluRay-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "cut": ["directors"], "source": ["bluray"]}),
    ("Movie.Title.2020.Extended.Theatrical.1080p.BluRay-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "cut": ["extended", "theatrical"], "source": ["bluray"]}),
    ("Movie.Title.2009.IMAX.2160p.WEB-DL.HDR10Plus-GRP", "GRP", None, None, None,
     {"res": ["2160p"], "dr": ["hdr10plus"], "cut": ["imax"], "source": ["webdl"]}),
    ("Movie.Title.2010.UNRATED.4K.HLG.WEB-DL-GRP", "GRP", None, None, None,
     {"res": ["2160p"], "dr": ["hlg"], "cut": ["unrated"], "source": ["webdl"]}),
    ("Movie.Title.2010.Dolby.Vision.2160p.WEB-DL-GRP", "GRP", None, None, None,
     {"res": ["2160p"], "dr": ["dv"], "source": ["webdl"]}),
    # Rating words give way to a named cut (parser 2)
    ("Movie.Title.2004.Unrated.Directors.Cut.1080p.BluRay-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "cut": ["directors"], "source": ["bluray"]}),
    ("Movie Title 2012 Unrated Extended 1080p BluRay-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "cut": ["extended"], "source": ["bluray"]}),
    ("Movie.Title.2004.Unrated.Uncut.1080p-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "cut": ["unrated", "uncut"]}),
    # A pixel height beats 4K/UHD; "4K Remastered" is never a resolution (parser 2)
    ("Movie Title 1968 4K Remastered 1080p BluRay DD+ 5.1 x264-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Movie.Title.1992.4K.Restoration.BluRay-GRP", "GRP", None, None, None,
     {"source": ["bluray"]}),
    ("Movie.Title.2019.1080p.UHD.BluRay.x264-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    # "Season" before a year is a title, not a season (parser 2)
    ("Hunting Season 2025 1080p BluRay DD+ 5.1 x264-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Movie.Title.1984.576p.DVDRip.x264-GRP", "GRP", None, None, None,
     {"res": ["576p"], "source": ["dvd"]}),
    # Groups
    ("Movie.Title.2015.1080p.BluRay.DTS.x264-D-Z0N3", "D-Z0N3", None, None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Movie.Title.2015.1080p.WEB-DL", None, None, None, None,
     {"res": ["1080p"], "source": ["webdl"]}),
    ("Movie.Title.2015.1080p.BluRay.x264", None, None, None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    # Lookalikes that must not match
    ("S1m0ne.2002.1080p.BluRay-GRP", "GRP", None, None, None,
     {"res": ["1080p"], "source": ["bluray"]}),
    ("Movie.Title.2015.DVD.1920x1080-GRP", "GRP", None, None, None,
     {"source": ["dvd"]}),
    ("Movie.Title.2015.HDRip-GRP", "GRP", None, None, None, {}),
]
# fmt: on


@pytest.mark.parametrize(("name", "group", "scope", "season", "episode", "attributes"), CASES)
def test_parse(name, group, scope, season, episode, attributes):
    e = parse(name)
    assert (e.group, e.scope, e.season, e.episode) == (group, scope, season, episode)
    assert e.attributes == attributes


def test_adapter_evidence_wins_field_by_field():
    e = evidence_for(
        "Show.S01E05.2160p.WEB-DL.DV-GRP",
        {
            "scope": "season",
            "season": 1,
            "resolution": "1080p",
            "attributes": {"lang": ["en", "fr"]},
        },
    )
    assert e.scope == "season" and e.season == 1 and e.episode is None
    assert e.group == "GRP"  # not sent by the adapter: the parser's value stays
    assert e.attributes == {
        "res": ["1080p"],
        "dr": ["dv"],
        "source": ["webdl"],
        "lang": ["en", "fr"],
    }


def test_adapter_movie_scope_drops_parsed_numbers():
    e = evidence_for("Movie.S01.2160p-GRP", {"scope": "movie"})
    assert (e.scope, e.season, e.episode) == ("movie", None, None)


def test_no_adapter_evidence():
    assert evidence_for("Show.S01.1080p-GRP", None) == parse("Show.S01.1080p-GRP")
    assert evidence_for("Show.S01.1080p-GRP", {}) == parse("Show.S01.1080p-GRP")


def test_json_round_trip():
    e = parse("Show.S01.2160p.WEB-DL.DV.HDR-GRP")
    assert Evidence(**e.to_json()) == e


def test_reparse_requeues_all_but_completed_and_dismissed(db):
    from sqlalchemy import select, text

    from enc0re.cli import main
    from enc0re.models import Sighting

    db.execute(
        text(
            "INSERT INTO release_source (name, label, token_hash) VALUES ('s', 'S', 'h');"
            "INSERT INTO sighting (source_id, source_item_id, raw_name, published_at,"
            " match_status, match_reason) VALUES"
            " (1, 'a', 'A', now(), 'unresolved', 'ambiguous_variant'),"
            " (1, 'b', 'B', now(), 'ignored', 'not_our_group'),"
            " (1, 'c', 'C', now(), 'matched', 'no_active_claim'),"
            " (1, 'd', 'D', now(), 'matched', 'completed'),"
            " (1, 'e', 'E', now(), 'dismissed', NULL)"
        )
    )
    db.commit()

    def statuses():
        db.expire_all()
        return {s.source_item_id: s.match_status for s in db.scalars(select(Sighting))}

    assert main(["reparse", "--unresolved"]) == 0
    assert statuses() == {
        "a": "pending",
        "b": "ignored",
        "c": "matched",
        "d": "matched",
        "e": "dismissed",
    }
    assert main(["reparse"]) == 0
    assert statuses() == {
        "a": "pending",
        "b": "pending",
        "c": "pending",
        "d": "matched",
        "e": "dismissed",
    }


def _cut(*values: tuple[str, str]) -> QualifierDef:
    return QualifierDef(
        key="cut",
        label="Cut",
        values=[QualifierValueDef(key=k, label=label) for k, label in values],
    )


CUTS = _cut(("directors", "Director's Cut"), ("extended", "Extended"), ("unrated", "Unrated"))


@pytest.mark.parametrize(
    ("name", "cut"),
    [
        ("Movie 2004 Unrated Director's Cut 1080p-GRP", ["directors"]),
        ("Movie 2004 Unrated 1080p-GRP", ["unrated"]),
        ("Movie Unrated 2025 1080p-GRP", ["unrated"]),  # a cut before the year still counts
        ("Movie 2004 Extended Director's Cut 1080p-GRP", ["directors", "extended"]),
    ],
)
def test_rating_words_give_way_in_a_qualifier(name, cut):
    assert parse(name, [CUTS]).attributes["cut"] == cut


def test_whole_phrase_value_wins_over_rating_rule():
    cuts = _cut(*[(v.key, v.label) for v in CUTS.values], ("unrated-dc", "Unrated Director's Cut"))
    e = parse("Movie 2004 Unrated Director's Cut 1080p-GRP", [cuts])
    assert e.attributes["cut"] == ["unrated-dc"]


@pytest.mark.parametrize(
    ("name", "titles", "cut", "scope", "season"),
    [
        # The catalog title is not read for tags
        (
            "South.Park.Bigger.Longer.and.Uncut.1999.2160p-GRP",
            ["South Park: Bigger, Longer & Uncut"],
            None,
            None,
            None,
        ),
        ("Uncut Gems 2019 1080p-GRP", ["Uncut Gems"], None, None, None),
        ("Uncut Gems 2019 1080p-GRP", [], ["uncut"], None, None),
        ("Hunting.Season.S01.1080p-GRP", ["Hunting Season"], None, "season", 1),
        ("Movie.Season.2.1080p-GRP", ["Movie Season 2"], None, None, None),
        # Tags after the title still count; the longest title wins
        ("Uncut Gems 2019 Unrated 1080p-GRP", ["Uncut", "Uncut Gems"], ["unrated"], None, None),
        # A name that doesn't start with the title is read whole
        ("The Uncut Gems 2019 1080p-GRP", ["Uncut Gems"], ["uncut"], None, None),
        # A title that is the whole name skips nothing
        ("Uncut-GRP", ["Uncut-GRP"], ["uncut"], None, None),
    ],
)
def test_title_is_not_read_for_tags(name, titles, cut, scope, season):
    e = parse(name, titles=titles)
    assert e.attributes.get("cut") == cut
    assert (e.scope, e.season) == (scope, season)
    assert e.group == "GRP" or name == "Uncut-GRP"
