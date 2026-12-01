"""Milestone 2.2: versioned variant profiles, re-keying, review, and scopes."""

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from claims.models import Claim, Release, VariantProfile
from claims.variants import (
    DEFAULT_PROFILE,
    Profile,
    ProfileDef,
    apply_profile,
    current_profile,
    parse_key,
    review_items,
    variant_key,
)
from tests.conftest import login, make_user

RES = {
    "key": "res",
    "label": "Resolution",
    "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}],
}
DR = {
    "key": "dr",
    "label": "Dynamic range",
    "values": [
        {"key": "sdr", "label": "SDR"},
        {"key": "hdr", "label": "HDR"},
        {"key": "dv", "label": "DV"},
    ],
    "default": "sdr",
}
RES_DR = {
    "attributes": [RES, DR],
    "variants": [
        {"res": "1080p", "dr": "sdr"},
        {"res": "2160p", "dr": "sdr"},
        {"res": "2160p", "dr": "hdr"},
        {"res": "2160p", "dr": "dv"},
    ],
}
RES_ONLY = {"attributes": [RES], "variants": [{"res": "1080p"}, {"res": "2160p"}]}


# ---------------------------------------------------------------- pure functions


def test_variant_key_is_canonical():
    assert variant_key({"res": "2160p", "dr": "hdr"}) == "dr=hdr|res=2160p"
    assert variant_key({"dr": "hdr", "res": "2160p"}) == "dr=hdr|res=2160p"
    assert parse_key("dr=hdr|res=2160p") == {"dr": "hdr", "res": "2160p"}
    with pytest.raises(ValueError):
        parse_key("res=2160p|garbage")


@pytest.mark.parametrize(
    "bad",
    [
        {"attributes": [RES], "variants": [{"res": "720p"}]},  # unknown value
        {"attributes": [RES, DR], "variants": [{"res": "1080p"}]},  # missing attribute
        {"attributes": [RES], "variants": [{"res": "1080p"}, {"res": "1080p"}]},  # duplicate
        {"attributes": [RES, RES], "variants": [{"res": "1080p"}]},  # duplicate attribute
        {"attributes": [{**DR, "default": "hlg"}], "variants": [{"dr": "sdr"}]},  # bad default
        {"attributes": [{**RES, "key": "Res!"}], "variants": [{"Res!": "1080p"}]},  # bad slug
        {"attributes": [RES], "variants": []},  # no variants
    ],
)
def test_invalid_profiles_are_rejected(bad):
    with pytest.raises(ValidationError):
        ProfileDef.model_validate(bad)


def test_projection_uses_attribute_defaults():
    p = Profile.build(2, ProfileDef.model_validate(RES_DR))
    assert p.project("res=1080p") == "dr=sdr|res=1080p"  # dr filled from its default
    assert p.project("dr=hdr|res=1080p") is None  # 1080p HDR is not enabled
    assert p.project("nonsense") is None
    assert [v.label for v in p.variants][:2] == ["1080p · SDR", "2160p · SDR"]

    back = Profile.build(3, ProfileDef.model_validate(RES_ONLY))
    assert back.project("dr=dv|res=2160p") == "res=2160p"  # dropped attribute ignored


# ---------------------------------------------------------------- database


def add_claim(db, member, key, tmdb_id=1, media_type="movie", season=None):
    claim = Claim(
        member_id=member.id,
        media_type=media_type,
        tmdb_id=tmdb_id,
        season_number=season,
        variant_key=key,
        title_snapshot=f"Title {tmdb_id}",
    )
    db.add(claim)
    db.commit()
    return claim


def test_migration_seeds_default_profile(db):
    p = current_profile(db)
    assert p.version == 1
    assert p.definition == DEFAULT_PROFILE
    assert p.keys == {"res=1080p", "res=2160p"}


def test_adding_an_attribute_rekeys_claims_and_releases(db):
    member = make_user(db, "ann")
    claim = add_claim(db, member, "res=1080p")
    db.add(Release(media_type="movie", tmdb_id=2, variant_key="res=2160p", title_snapshot="x"))
    db.commit()

    change = apply_profile(db, ProfileDef.model_validate(RES_DR), member.id)
    db.commit()
    assert (change.version, change.rekeyed_claims, change.rekeyed_releases) == (2, 1, 1)
    assert change.review == []

    db.refresh(claim)
    assert (claim.variant_key, claim.profile_version) == ("dr=sdr|res=1080p", 2)
    assert db.scalar(select(Release.variant_key)) == "dr=sdr|res=2160p"
    assert current_profile(db).version == 2


def test_collisions_keep_old_keys_and_are_reported(db):
    member = make_user(db, "ann")
    apply_profile(db, ProfileDef.model_validate(RES_DR), member.id)
    db.commit()
    hdr = add_claim(db, member, "dr=hdr|res=2160p", tmdb_id=7)
    dv = add_claim(db, member, "dr=dv|res=2160p", tmdb_id=7)
    other = add_claim(db, member, "dr=hdr|res=2160p", tmdb_id=8)

    change = apply_profile(db, ProfileDef.model_validate(RES_ONLY), member.id)
    db.commit()

    assert {(i.claim_id, i.reason, i.proposed_key) for i in change.review} == {
        (hdr.id, "collision", "res=2160p"),
        (dv.id, "collision", "res=2160p"),
    }
    for c in (hdr, dv, other):
        db.refresh(c)
    assert hdr.variant_key == "dr=hdr|res=2160p"  # untouched
    assert dv.variant_key == "dr=dv|res=2160p"
    assert other.variant_key == "res=2160p"  # no conflict on its title, so it moved
    assert {i.claim_id for i in review_items(db)} == {hdr.id, dv.id}


def test_a_claim_on_a_legacy_key_blocks_moves_onto_that_key(db):
    """A claim stuck on its old key still occupies it; others may not move onto it."""
    member = make_user(db, "ann")
    apply_profile(db, ProfileDef.model_validate(RES_DR), member.id)
    db.commit()
    legacy = add_claim(db, member, "res=2160p", tmdb_id=9)  # left over from version 1
    mover = add_claim(db, member, "dr=hdr|res=2160p", tmdb_id=9)

    change = apply_profile(db, ProfileDef.model_validate(RES_ONLY), member.id)
    db.commit()
    assert {i.claim_id for i in change.review} == {legacy.id, mover.id}
    db.refresh(mover)
    assert mover.variant_key == "dr=hdr|res=2160p"


def test_removed_variant_is_reported_not_cancelled(db):
    member = make_user(db, "ann")
    claim = add_claim(db, member, "res=2160p")
    change = apply_profile(
        db, ProfileDef.model_validate({"attributes": [RES], "variants": [{"res": "1080p"}]}), None
    )
    db.commit()
    assert [(i.claim_id, i.reason) for i in change.review] == [(claim.id, "not_in_profile")]
    db.refresh(claim)
    assert (claim.state, claim.variant_key) == ("active", "res=2160p")


def test_closed_claims_are_never_rekeyed(db):
    member = make_user(db, "ann")
    claim = add_claim(db, member, "res=1080p")
    claim.state = "completed"
    db.commit()
    apply_profile(db, ProfileDef.model_validate(RES_DR), None)
    db.commit()
    db.refresh(claim)
    assert (claim.variant_key, claim.profile_version) == ("res=1080p", 1)


# ---------------------------------------------------------------- API


def test_group_endpoint_and_variants(client, db):
    make_user(db, "member")
    login(client, "member")
    group = client.get("/api/group").json()
    assert group["scopes"] == ["movie", "season"]
    assert group["profile"]["version"] == 1
    assert [v["key"] for v in client.get("/api/variants").json()] == ["res=1080p", "res=2160p"]


def test_preview_changes_nothing(client, db):
    make_user(db, "boss", role="manager")
    member = make_user(db, "ann")
    claim = add_claim(db, member, "res=1080p")
    login(client, "boss")

    r = client.post("/api/variant-profile/preview", json=RES_DR)
    assert r.status_code == 200, r.text
    assert r.json()["rekeyed_claims"] == 1

    db.refresh(claim)
    assert claim.variant_key == "res=1080p"
    assert db.scalar(select(VariantProfile.version).order_by(VariantProfile.version.desc())) == 1


def test_apply_and_review_via_api(client, db):
    make_user(db, "boss", role="manager")
    member = make_user(db, "ann")
    login(client, "boss")
    assert client.put("/api/variant-profile", json=RES_DR).status_code == 200
    add_claim(db, member, "dr=hdr|res=2160p", tmdb_id=3)
    add_claim(db, member, "dr=dv|res=2160p", tmdb_id=3)

    r = client.put("/api/variant-profile", json=RES_ONLY)
    body = r.json()
    assert body["version"] == 3
    assert {i["reason"] for i in body["review"]} == {"collision"}
    assert {i["member"] for i in body["review"]} == {"ann"}

    review = client.get("/api/variant-profile/review").json()
    assert len(review) == 2 and review[0]["title"] == "Title 3"


def test_invalid_profile_is_a_422(client, db):
    make_user(db, "boss", role="manager")
    login(client, "boss")
    r = client.put("/api/variant-profile", json={"attributes": [RES], "variants": [{"res": "8k"}]})
    assert r.status_code == 422


def test_profile_endpoints_require_manager(client, db):
    make_user(db, "member")
    login(client, "member")
    assert client.put("/api/variant-profile", json=RES_DR).status_code == 403
    assert client.post("/api/variant-profile/preview", json=RES_DR).status_code == 403
    assert client.get("/api/variant-profile/review").status_code == 403
    assert client.patch("/api/group", json={"scopes": ["season"]}).status_code == 403


def test_season_only_group_rejects_movie_browse(client, db):
    make_user(db, "boss", role="manager")
    login(client, "boss")
    assert client.patch("/api/group", json={"scopes": []}).status_code == 422
    r = client.patch("/api/group", json={"scopes": ["season"], "name": "Seasons Only"})
    assert r.json()["scopes"] == ["season"]
    assert r.json()["name"] == "Seasons Only"

    movie = client.get("/api/browse", params={"media_type": "movie", "variant": "res=1080p"})
    assert movie.status_code == 422
    assert "movies" in movie.json()["detail"]
    tv = client.get("/api/browse", params={"media_type": "tv", "variant": "res=1080p"})
    assert tv.status_code == 200
    stale = client.get("/api/browse", params={"media_type": "tv", "variant": "dr=hdr|res=2160p"})
    assert stale.status_code == 422
