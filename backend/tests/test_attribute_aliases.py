"""Labels and aliases on every attribute value, and the managers' name tester."""

import pytest
from pydantic import ValidationError

from enc0re.matching.parser import parse
from enc0re.variants import AttributeDef, ProfileDef
from tests.conftest import login, make_user

AUDIO = AttributeDef.model_validate(
    {
        "key": "audio",
        "label": "Audio",
        "values": [
            {"key": "atmos", "label": "Atmos", "aliases": ["TrueHD Atmos", "DDP Atmos"]},
            {"key": "dts-x", "label": "DTS:X", "aliases": ["DTSX"]},
            {"key": "other", "label": "Other"},
        ],
        "default": "other",
    }
)
DR = AttributeDef.model_validate(
    {
        "key": "dr",
        "label": "Dynamic Range",
        "values": [
            {"key": "sdr", "label": "SDR"},
            {"key": "hdr", "label": "HDR10"},
            {"key": "dv", "label": "Dolby Vision"},
        ],
        "default": "sdr",
    }
)


@pytest.mark.parametrize(
    ("name", "audio"),
    [
        ("Movie.2001.2160p.UHD.BluRay.TrueHD.Atmos.7.1-GRP", ["atmos"]),
        ("Movie 2001 1080p DTS-X-GRP", ["dts-x"]),
        ("Movie.2001.1080p.DTSX-GRP", ["dts-x"]),
        ("Movie.2001.1080p.DTS-GRP", None),
    ],
)
def test_a_new_attribute_matches_by_label_and_alias(name, audio):
    assert parse(name, attributes=[AUDIO]).attributes.get("audio") == audio


def test_built_in_patterns_win_where_they_find_a_profile_value():
    # Built in: DV and HDR. The profile's spellings add nothing here.
    assert parse("Movie.2160p.DV.HDR-GRP", attributes=[DR]).attributes["dr"] == ["dv", "hdr"]
    # Built in finds nothing; the label "SDR" does.
    assert parse("Movie.2160p.SDR-GRP", attributes=[DR]).attributes["dr"] == ["sdr"]
    assert "dr" not in parse("Movie.2160p.SDR-GRP").attributes


def test_spellings_must_name_one_value():
    with pytest.raises(ValidationError, match="names both"):
        AttributeDef.model_validate(
            {
                "key": "audio",
                "label": "Audio",
                "values": [
                    {"key": "atmos", "label": "Atmos"},
                    {"key": "other", "label": "Other", "aliases": ["atmos"]},
                ],
            }
        )


def test_try_a_name_against_a_draft(client, db):
    make_user(db, "boss", role="manager")
    login(client, "boss")
    draft = ProfileDef(
        attributes=[
            AttributeDef.model_validate(
                {
                    "key": "res",
                    "label": "Resolution",
                    "values": [{"key": "2160p", "label": "2160p"}],
                }
            ),
            AUDIO,
        ],
        variants=[{"res": "2160p", "audio": "atmos"}, {"res": "2160p", "audio": "other"}],
    ).model_dump()
    r = client.post(
        "/api/variant-profile/try",
        json={"name": "Movie.2001.2160p.TrueHD.Atmos-GRP", "definition": draft},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["outcome"] == "ok" and body["group"] == "GRP"
    assert body["attributes"]["audio"] == ["atmos"]
    assert [v["label"] for v in body["variants"]] == ["2160p · Atmos"]
    # The current profile (1080p and 2160p) knows no audio.
    r = client.post("/api/variant-profile/try", json={"name": "Movie.2001.720p-GRP"})
    assert r.json()["outcome"] == "none"


def test_try_is_for_managers(client, db):
    make_user(db, "ann")
    login(client, "ann")
    assert client.post("/api/variant-profile/try", json={"name": "x"}).status_code == 403
