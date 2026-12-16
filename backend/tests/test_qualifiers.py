"""Variant qualifiers (cuts, extras) outside the enumerated variants.

docs/scope/variant-qualifiers.md, docs/reference/decisions/0003-variant-qualifiers.md.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from enc0re.ingest import hash_token
from enc0re.matching.apply import process_sighting
from enc0re.matching.match import Facts, decide
from enc0re.matching.parser import parse
from enc0re.models import (
    CatalogSeason,
    CatalogTitle,
    Claim,
    CustomQualifierValue,
    Release,
    ReleaseSource,
    Sighting,
    VariantProfile,
)
from enc0re.settings import set_setting
from enc0re.variants import (
    ATTRIBUTE_PRESETS,
    QUALIFIER_PRESETS,
    Profile,
    ProfileDef,
    apply_profile,
    current_profile,
    review_items,
    with_qualifiers,
)
from tests.conftest import login, make_user

RES = {
    "key": "res",
    "label": "Resolution",
    "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}],
}
CUT = {
    "key": "cut",
    "label": "Cut",
    "values": [
        {"key": "directors", "label": "Director's Cut", "aliases": ["Directors Edition"]},
        {"key": "extended", "label": "Extended", "aliases": ["Extended Cut"]},
        {"key": "theatrical", "label": "Theatrical"},
    ],
}
EXTRA = {
    "key": "extra",
    "label": "Extra",
    "values": [
        {"key": "imax", "label": "IMAX"},
        {"key": "imax-enhanced", "label": "IMAX Enhanced"},
        {"key": "open-matte", "label": "Open Matte"},
    ],
}
BASE = {"attributes": [RES], "variants": [{"res": "1080p"}, {"res": "2160p"}]}
QUALIFIED = {**BASE, "qualifiers": [CUT, EXTRA]}

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}


def profile(definition=QUALIFIED) -> Profile:
    return Profile.build(2, ProfileDef.model_validate(definition))


def use(db, definition=QUALIFIED):
    change = apply_profile(db, ProfileDef.model_validate(definition), None)
    db.commit()
    return change


# ---------------------------------------------------------------- definition and keys


def test_stored_profiles_without_qualifiers_still_load():
    """A definition stored before 0.2 has no `qualifiers` key."""
    p = profile(BASE)
    assert p.definition.qualifiers == []
    assert p.keys == {"res=1080p", "res=2160p"}


@pytest.mark.parametrize(
    "bad",
    [
        {**BASE, "qualifiers": [{**CUT, "key": "res"}]},  # clashes with an attribute
        {**BASE, "qualifiers": [CUT, CUT]},  # duplicate qualifier
        {**BASE, "qualifiers": [{**CUT, "values": []}]},  # no values
        {**BASE, "qualifiers": [{**CUT, "values": [*CUT["values"], CUT["values"][0]]}]},
        # "Director's Cut" and "Directors Cut" are one spelling
        {
            **BASE,
            "qualifiers": [
                {
                    **CUT,
                    "values": [
                        *CUT["values"],
                        {"key": "dc", "label": "DC", "aliases": ["Directors Cut"]},
                    ],
                }
            ],
        },
        {**BASE, "qualifiers": [{**CUT, "values": [{"key": "x", "label": "X", "aliases": [" "]}]}]},
    ],
)
def test_invalid_qualifiers_are_rejected(bad):
    with pytest.raises(ValidationError):
        ProfileDef.model_validate(bad)


def test_attribute_presets_build_a_profile_the_parser_can_fill():
    definition = ProfileDef.model_validate(
        {
            "attributes": [a.model_dump() for a in ATTRIBUTE_PRESETS],
            "variants": [
                {"res": "1080p", "dr": "sdr"},
                {"res": "2160p", "dr": "hdr10plus"},
                {"res": "2160p", "dr": "dv"},
            ],
        }
    )
    p = Profile.build(1, definition)
    assert p.label("dr=dv|res=2160p") == "2160p · Dolby Vision"
    # Every value the parser reports for these attributes is a preset value.
    for name, res, dr in [
        ("Movie.2020.2160p.WEB-DL.DV-GRP", "2160p", "dv"),
        ("Movie.2020.2160p.HDR10Plus-GRP", "2160p", "hdr10plus"),
        ("Movie.2020.720p.HDTV-GRP", "720p", None),
    ]:
        found = parse(name).attributes
        assert found["res"] == [res]
        assert found.get("dr") == ([dr] if dr else None)
        assert res in {v.key for v in ATTRIBUTE_PRESETS[0].values}
        assert dr is None or dr in {v.key for v in ATTRIBUTE_PRESETS[1].values}


def test_presets_validate_and_sit_outside_the_cap():
    definition = ProfileDef.model_validate(
        {**BASE, "qualifiers": [q.model_dump() for q in QUALIFIER_PRESETS]}
    )
    assert [q.key for q in definition.qualifiers] == ["cut", "extra"]
    assert "open-matte" in {v.key for v in definition.qualifiers[1].values}
    # 2 base variants; qualifiers add no enumerated variants.
    assert len(Profile.build(1, definition).variants) == 2


def test_keys_labels_and_claimability():
    p = profile()
    key = with_qualifiers("res=2160p", {"cut": "directors", "extra": None})
    assert key == "cut=directors|res=2160p"
    assert p.claimable("res=2160p") and p.claimable(key)
    assert p.claimable("cut=directors|extra=imax|res=2160p")
    assert p.label("cut=directors|extra=imax|res=2160p") == "2160p · Director's Cut · IMAX"
    assert p.label("res=2160p") == "2160p"
    assert p.split(key) == ("res=2160p", {"cut": "directors"})
    for bad in ("cut=uncut|res=2160p", "edition=x|res=2160p", "cut=directors", "res=720p"):
        assert not p.claimable(bad)
        assert p.label(bad) is None and p.label_or_key(bad) == bad
    with pytest.raises(ValueError):
        with_qualifiers("res=2160p", {"res": "1080p"})


# ---------------------------------------------------------------- parser


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Movie.1999.Directors.Cut.1080p.BluRay-GRP", {"cut": ["directors"]}),
        ("Movie.1999.Director's.Cut.1080p.BluRay-GRP", {"cut": ["directors"]}),
        ("Movie 1999 DIRECTORS EDITION 1080p-GRP", {"cut": ["directors"]}),
        ("Movie.1999.Extended.Cut.1080p-GRP", {"cut": ["extended"]}),
        ("Movie.1999.IMAX.Enhanced.2160p-GRP", {"extra": ["imax-enhanced"]}),  # longest wins
        ("Movie.1999.IMAX.2160p-GRP", {"extra": ["imax"]}),
        (
            "Movie.1999.Open.Matte.Extended.1080p-GRP",
            {"cut": ["extended"], "extra": ["open-matte"]},
        ),
        ("Movie.1999.Extended.Theatrical.1080p-GRP", {"cut": ["extended", "theatrical"]}),
        ("Movie.1999.1080p.BluRay-GRP", {}),
        # The built-in list knew "Unrated"; this profile's cut list doesn't.
        ("Movie.1999.Unrated.1080p-GRP", {}),
        # Whole words only.
        ("Movie.1999.Extendedly.1080p-GRP", {}),
    ],
)
def test_parser_reads_qualifiers_from_the_profile(name, expected):
    qualifiers = profile().definition.qualifiers
    attributes = parse(name, qualifiers).attributes
    assert {k: v for k, v in attributes.items() if k in ("cut", "extra")} == expected


def test_parser_keeps_built_in_cuts_without_a_cut_qualifier():
    assert parse("Movie.1999.Unrated.1080p-GRP").attributes["cut"] == ["unrated"]
    assert parse("Movie.1999.Unrated.1080p-GRP", profile(BASE).definition.qualifiers).attributes[
        "cut"
    ] == ["unrated"]


# ---------------------------------------------------------------- matching


@pytest.fixture
def world(db):
    db.add_all(
        [
            CatalogTitle(media_type="movie", tmdb_id=603, title="Movie"),
            CatalogTitle(media_type="tv", tmdb_id=1399, title="Show"),
            CatalogSeason(series_id=1399, season_number=1),
        ]
    )
    set_setting(db, "matching.group_tags", ["GRP"])
    db.commit()
    use(db)
    ann = make_user(db, "ann")
    return {"ann": ann.id}


def add_claim(db, member_id, key, created=T0) -> int:
    c = Claim(
        member_id=member_id,
        media_type="movie",
        tmdb_id=603,
        variant_key=key,
        title_snapshot="Movie",
        created_at=created,
    )
    db.add(c)
    db.commit()
    return c.id


def facts(name, *, hours=24, evidence=None) -> Facts:
    return Facts(
        raw_name=name,
        published_at=T0 + timedelta(hours=hours),
        external_ids=MOVIE,
        evidence=evidence or {},
        mode="trusted",
    )


def test_qualified_release_completes_only_its_qualified_claim(db, world):
    plain = add_claim(db, world["ann"], "res=1080p")
    dc = add_claim(db, world["ann"], "cut=directors|res=1080p")

    d = decide(db, facts("Movie.1999.Directors.Cut.1080p.BluRay-GRP"))
    assert (d.reason, d.claim_id) == ("completed", dc)
    assert d.unit.variant_key == "cut=directors|res=1080p"

    d = decide(db, facts("Movie.1999.1080p.BluRay-GRP"))
    assert (d.reason, d.claim_id) == ("completed", plain)


def test_qualifier_mismatch_never_completes(db, world):
    add_claim(db, world["ann"], "res=1080p")
    d = decide(db, facts("Movie.1999.Extended.1080p.BluRay-GRP"))
    assert d.reason == "no_active_claim"
    assert d.unit.variant_key == "cut=extended|res=1080p"

    db.execute(Claim.__table__.delete())
    add_claim(db, world["ann"], "cut=extended|res=1080p")
    d = decide(db, facts("Movie.1999.1080p.BluRay-GRP"))
    assert d.reason == "no_active_claim"
    assert d.unit.variant_key == "res=1080p"


def test_two_values_of_one_qualifier_go_to_review(db, world):
    d = decide(db, facts("Movie.1999.Extended.Directors.Cut.1080p.BluRay-GRP"))
    assert (d.status, d.reason) == ("unresolved", "ambiguous_variant")
    assert "1080p · Director's Cut" in d.message and "1080p · Extended" in d.message


def test_one_value_of_each_qualifier_is_fine(db, world):
    d = decide(db, facts("Movie.1999.Extended.IMAX.2160p.BluRay-GRP"))
    assert d.unit.variant_key == "cut=extended|extra=imax|res=2160p"


def test_adapter_evidence_for_qualifiers(db, world):
    d = decide(db, facts("Movie.1999.1080p-GRP", evidence={"cut": "directors", "extra": "imax"}))
    assert d.unit.variant_key == "cut=directors|extra=imax|res=1080p"
    # A value the profile doesn't list fits no claimable variant.
    d = decide(db, facts("Movie.1999.1080p-GRP", evidence={"cut": "fan"}))
    assert (d.status, d.reason) == ("ignored", "variant_not_claimable")


def test_ingest_accepts_extra(client, db, world):
    db.add(ReleaseSource(name="t", label="T", mode="trusted", token_hash=hash_token("tok")))
    db.commit()
    r = client.post(
        "/api/ingest/v1/sightings",
        headers={"Authorization": "Bearer tok"},
        json={
            "contract": "1.0",
            "sightings": [
                {
                    "source_item_id": "1",
                    "raw_name": "Movie.1999.1080p-GRP",
                    "published_at": (T0 + timedelta(days=1)).isoformat(),
                    "external_ids": MOVIE,
                    "evidence": {"extra": "open-matte"},
                }
            ],
        },
    )
    assert r.status_code == 200, r.text
    sid = db.scalar(select(Sighting.id))
    process_sighting(db, sid)
    db.commit()
    db.expire_all()
    release = db.scalar(select(Release))
    assert release.variant_key == "extra=open-matte|res=1080p"


def test_repack_completes_by_chronology(db, world):
    """A claim made after release R exists; R.REPACK, published later, completes
    it. R itself never does (scope: "Re-releases")."""
    src = ReleaseSource(name="t", label="T", mode="trusted", token_hash=hash_token("t"))
    db.add(src)
    db.commit()

    def sight(item, name, at):
        s = Sighting(
            source_id=src.id,
            source_item_id=item,
            raw_name=name,
            published_at=at,
            external_ids=MOVIE,
            evidence={},
        )
        db.add(s)
        db.commit()
        process_sighting(db, s.id)
        db.commit()
        db.expire_all()
        return db.get(Sighting, s.id)

    original = sight("1", "Movie.1999.1080p.BluRay-GRP", T0 - timedelta(days=10))
    assert original.match_reason == "no_active_claim"
    claim_id = add_claim(db, world["ann"], "res=1080p", created=T0)

    # The original seen again (another source item, same name) is older than the claim.
    again = sight("2", "Movie.1999.1080p.BluRay-GRP", T0 - timedelta(days=10))
    assert again.match_reason == "predates_claim"
    assert db.get(Claim, claim_id).state == "active"

    repack = sight("3", "Movie.1999.REPACK.1080p.BluRay-GRP", T0 + timedelta(days=2))
    assert repack.match_reason == "completed"
    claim = db.get(Claim, claim_id)
    assert claim.state == "completed"
    assert claim.completed_sighting_id == repack.id


# ---------------------------------------------------------------- claiming


def test_claims_with_and_without_qualifiers(client, db, world):
    make_user(db, "bob")
    login(client, "ann")
    body = {"media_type": "movie", "tmdb_id": 603, "variant_key": "res=1080p"}

    r = client.get(
        "/api/claims/check",
        params={**body, "qualifier": ["cut=directors", "extra=imax"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["variant_label"] == "1080p · Director's Cut · IMAX"

    plain = client.post("/api/claims", json=body)
    assert plain.status_code == 201, plain.text
    dc = client.post("/api/claims", json={**body, "qualifiers": {"cut": "directors"}})
    assert dc.status_code == 201, dc.text
    assert dc.json()["variant_key"] == "cut=directors|res=1080p"
    assert dc.json()["variant_label"] == "1080p · Director's Cut"
    # "none" from the dropdown sends null or leaves the key out.
    same = client.post("/api/claims", json={**body, "qualifiers": {"cut": None}})
    assert same.status_code == 409 and same.json()["detail"]["code"] == "taken"

    client.cookies.clear()
    login(client, "bob")
    taken = client.post("/api/claims", json={**body, "qualifiers": {"cut": "directors"}})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "taken"
    other = client.post("/api/claims", json={**body, "qualifiers": {"cut": "extended"}})
    assert other.status_code == 201

    for bad in ({"cut": "fan"}, {"edition": "x"}, {"res": "2160p"}):
        r = client.post("/api/claims", json={**body, "qualifiers": bad})
        assert r.status_code == 422 and r.json()["detail"]["code"] == "unknown_variant", bad
    r = client.get("/api/claims/check", params={**body, "qualifier": "cut=fan"})
    assert r.status_code == 422


def test_qualifiers_endpoint(client, db, world):
    login(client, "ann")
    r = client.get("/api/qualifiers")
    assert r.status_code == 200
    assert [q["key"] for q in r.json()] == ["cut", "extra"]
    assert r.json()[0]["values"][0] == {
        "key": "directors",
        "label": "Director's Cut",
        "aliases": ["Directors Edition"],
        "custom": False,
    }
    # Browse availability stays on base variants.
    assert [v["key"] for v in client.get("/api/variants").json()] == ["res=1080p", "res=2160p"]


def test_existing_release_rule_is_per_qualified_variant(client, db, world):
    db.add(
        Release(
            media_type="movie",
            tmdb_id=603,
            variant_key="cut=directors|res=1080p",
            title_snapshot="Movie",
            name="Movie.1999.Directors.Cut.1080p-GRP",
        )
    )
    db.commit()
    login(client, "ann")
    body = {"media_type": "movie", "tmdb_id": 603, "variant_key": "res=1080p"}
    assert client.get("/api/claims/check", params=body).json()["releases"] == []
    check = client.get("/api/claims/check", params={**body, "qualifier": "cut=directors"}).json()
    assert len(check["releases"]) == 1 and check["needs_confirmation"]


# ---------------------------------------------------------------- profile changes


def test_adding_qualifiers_keeps_every_key(db):
    ann = make_user(db, "ann")
    use(db, BASE)
    db.add(
        Claim(
            member_id=ann.id,
            media_type="movie",
            tmdb_id=1,
            variant_key="res=1080p",
            title_snapshot="M",
        )
    )
    db.commit()
    change = use(db, QUALIFIED)
    assert (change.rekeyed_claims, change.rekeyed_releases, change.review) == (0, 0, [])
    assert db.scalar(select(Claim.variant_key)) == "res=1080p"


def test_removing_a_used_value_goes_to_review(db, world):
    keep = add_claim(db, world["ann"], "cut=extended|res=1080p")
    gone = add_claim(db, world["ann"], "cut=directors|res=1080p")
    db.add(
        Release(
            media_type="movie",
            tmdb_id=603,
            variant_key="cut=directors|res=1080p",
            title_snapshot="Movie",
        )
    )
    db.commit()
    without_dc = {
        **BASE,
        "qualifiers": [{**CUT, "values": [v for v in CUT["values"] if v["key"] != "directors"]}],
    }
    change = use(db, without_dc)
    assert [(i.claim_id, i.reason) for i in change.review] == [(gone, "not_in_profile")]
    assert {c.id: c.state for c in db.scalars(select(Claim))} == {keep: "active", gone: "active"}
    # The release keeps its key rather than turning into a plain 1080p release.
    assert db.scalar(select(Release.variant_key)) == "cut=directors|res=1080p"
    assert [i.claim_id for i in review_items(db)] == [gone]


def test_removing_a_whole_qualifier_goes_to_review(db, world):
    plain = add_claim(db, world["ann"], "res=1080p")
    imax = add_claim(db, world["ann"], "extra=imax|res=1080p")
    change = use(db, {**BASE, "qualifiers": [CUT]})
    assert [(i.claim_id, i.reason) for i in change.review] == [(imax, "not_in_profile")]
    assert db.get(Claim, plain).variant_key == "res=1080p"
    assert db.get(Claim, imax).variant_key == "extra=imax|res=1080p"


def test_rekeying_carries_qualifiers(db, world):
    """Adding a base attribute with a default re-keys qualified claims too."""
    dc = add_claim(db, world["ann"], "cut=directors|res=2160p")
    dr = {
        "key": "dr",
        "label": "Dynamic range",
        "values": [{"key": "sdr", "label": "SDR"}, {"key": "dv", "label": "DV"}],
        "default": "sdr",
    }
    change = use(
        db,
        {
            "attributes": [RES, dr],
            "variants": [{"res": "2160p", "dr": "sdr"}, {"res": "2160p", "dr": "dv"}],
            "qualifiers": [CUT],
        },
    )
    assert change.review == []
    assert db.get(Claim, dc).variant_key == "cut=directors|dr=sdr|res=2160p"
    assert (
        current_profile(db).label(db.get(Claim, dc).variant_key) == "2160p · SDR · Director's Cut"
    )


def test_profile_change_rematches_waiting_sightings(client, db, world):
    src = ReleaseSource(name="t", label="T", mode="trusted", token_hash=hash_token("t"))
    db.add(src)
    db.commit()
    s = Sighting(
        source_id=src.id,
        source_item_id="1",
        raw_name="Movie.1999.Directors.Cut.Extended.1080p-GRP",
        published_at=T0,
        external_ids=MOVIE,
        evidence={},
        match_status="unresolved",
        match_reason="ambiguous_variant",
    )
    db.add(s)
    db.commit()
    make_user(db, "boss", role="admin")
    login(client, "boss")
    r = client.put("/api/variant-profile", json=BASE)
    assert r.status_code == 200, r.text
    db.expire_all()
    assert db.get(Sighting, s.id).match_status == "pending"


def test_group_profile_offers_presets(client, db, world):
    login(client, "ann")
    presets = client.get("/api/group").json()["profile"]["qualifier_presets"]
    assert [p["key"] for p in presets] == ["cut", "extra"]


# ---------------------------------------------------------------- lists


def test_title_page_release_list_and_read_api(client, db, world):
    db.add_all(
        [
            Release(
                media_type="movie",
                tmdb_id=603,
                variant_key="cut=directors|res=1080p",
                title_snapshot="Movie",
                name="Movie.1999.Directors.Cut.1080p-GRP",
            ),
            Release(
                media_type="movie",
                tmdb_id=603,
                variant_key="res=2160p",
                title_snapshot="Movie",
                name="Movie.1999.2160p-GRP",
            ),
        ]
    )
    db.commit()
    add_claim(db, world["ann"], "extra=imax|res=2160p")
    login(client, "ann")

    page = client.get("/api/titles/movie/603/history").json()
    assert {r["variant_label"] for r in page["releases"]} == {"1080p · Director's Cut", "2160p"}
    assert page["claims"][0]["variant_label"] == "2160p · IMAX"

    # The members' list: a base variant filter also finds its qualified releases.
    names = lambda **p: [  # noqa: E731
        r["name"] for r in client.get("/api/releases", params=p).json()["items"]
    ]
    assert names(variant_key="res=1080p") == ["Movie.1999.Directors.Cut.1080p-GRP"]
    assert names(variant_key="cut=directors|res=1080p") == ["Movie.1999.Directors.Cut.1080p-GRP"]
    assert names(variant_key="res=2160p") == ["Movie.1999.2160p-GRP"]

    token = client.post("/api/account/tokens", json={"name": "t"}).json()["token"]
    body = client.get(
        "/api/v1/titles/movie/603", headers={"Authorization": f"Bearer {token}"}
    ).json()
    keys = [v["key"] for v in body["variants"]]
    assert keys == ["res=1080p", "res=2160p", "cut=directors|res=1080p", "extra=imax|res=2160p"]
    works = {w["variant_key"]: w for w in body["works"]}
    assert len(body["works"]) == 4
    assert works["cut=directors|res=1080p"]["state"] == "released"
    assert works["extra=imax|res=2160p"]["state"] == "claimed"
    assert works["res=1080p"]["state"] == "open"


def test_release_list_qualifier_filters(client, db, world):
    for key, name in [
        ("cut=directors|res=1080p", "Movie.Directors.Cut.1080p-GRP"),
        ("cut=directors|extra=imax|res=2160p", "Movie.Directors.Cut.IMAX.2160p-GRP"),
        ("extra=imax|res=2160p", "Movie.IMAX.2160p-GRP"),
        ("res=2160p", "Movie.2160p-GRP"),
    ]:
        db.add(
            Release(
                media_type="movie", tmdb_id=603, variant_key=key, title_snapshot="Movie", name=name
            )
        )
    db.commit()
    login(client, "ann")

    def names(**p) -> set[str]:
        return {r["name"] for r in client.get("/api/releases", params=p).json()["items"]}

    assert names(qualifier="cut=directors") == {
        "Movie.Directors.Cut.1080p-GRP",
        "Movie.Directors.Cut.IMAX.2160p-GRP",
    }
    # Combined with a base variant and a second qualifier.
    assert names(variant_key="res=2160p", qualifier=["cut=directors", "extra=imax"]) == {
        "Movie.Directors.Cut.IMAX.2160p-GRP"
    }
    # `key=` keeps releases without that qualifier.
    assert names(variant_key="res=2160p", qualifier="cut=") == {
        "Movie.IMAX.2160p-GRP",
        "Movie.2160p-GRP",
    }
    assert names(qualifier=["cut=", "extra="]) == {"Movie.2160p-GRP"}
    assert names(qualifier="cut=fan") == set()
    # The qualifier lists come with the page, for the filter dropdowns.
    page = client.get("/api/releases").json()
    assert [q["key"] for q in page["qualifiers"]] == ["cut", "extra"]
    first = page["qualifiers"][0]["values"][0]
    assert (first["key"], first["label"]) == ("directors", "Director's Cut")


# ---------------------------------------------------------------- custom values


def add_custom(client, label, aliases=(), qualifier="cut"):
    return client.post(
        f"/api/qualifiers/{qualifier}/values", json={"label": label, "aliases": list(aliases)}
    )


def test_a_member_adds_a_cut_and_claims_with_it(client, db, world):
    login(client, "ann")
    r = add_custom(client, "Redux", ["Redux Cut"])
    assert r.status_code == 201, r.text
    assert r.json() == {"key": "redux", "label": "Redux", "aliases": ["Redux Cut"], "custom": True}

    # Everyone's list has it now, marked custom; the manager's definition does not.
    cuts = next(q for q in client.get("/api/qualifiers").json() if q["key"] == "cut")
    assert {"key": "redux", "label": "Redux", "aliases": ["Redux Cut"], "custom": True} in cuts[
        "values"
    ]
    profile = client.get("/api/group").json()["profile"]
    assert "redux" not in {
        v["key"] for q in profile["definition"]["qualifiers"] for v in q["values"]
    }
    assert [v["key"] for v in profile["custom_values"]["cut"]] == ["redux"]

    body = {"media_type": "movie", "tmdb_id": 603, "variant_key": "res=1080p"}
    made = client.post("/api/claims", json={**body, "qualifiers": {"cut": "redux"}})
    assert made.status_code == 201, made.text
    assert made.json()["variant_key"] == "cut=redux|res=1080p"
    assert made.json()["variant_label"] == "1080p · Redux"


def test_a_custom_cut_completes_its_claim_by_name(db, client, world):
    login(client, "ann")
    assert add_custom(client, "Redux", ["Redux Cut"]).status_code == 201
    redux = add_claim(db, world["ann"], "cut=redux|res=1080p")
    plain = add_claim(db, world["ann"], "res=1080p")

    d = decide(db, facts("Movie.1999.Redux.Cut.1080p.BluRay-GRP"))
    assert (d.reason, d.claim_id) == ("completed", redux)
    d = decide(db, facts("Movie.1999.1080p.BluRay-GRP"))
    assert (d.reason, d.claim_id) == ("completed", plain)
    # Adapters can name it by key.
    d = decide(db, facts("Movie.1999.1080p-GRP", evidence={"cut": "redux"}))
    assert d.unit.variant_key == "cut=redux|res=1080p"


def test_custom_values_are_shared_and_never_duplicate_a_listed_cut(client, db, world):
    make_user(db, "bob")
    login(client, "ann")
    assert add_custom(client, "Redux").status_code == 201
    # Typing a name that is on the list returns that value instead.
    same = add_custom(client, "redux!")
    assert same.status_code == 200 and same.json()["key"] == "redux"
    listed = add_custom(client, "Directors Cut")
    assert listed.status_code == 200
    assert listed.json()["key"] == "directors" and listed.json()["custom"] is False
    client.cookies.clear()
    login(client, "bob")
    assert add_custom(client, "REDUX").json()["key"] == "redux"
    assert db.scalar(select(func.count()).select_from(CustomQualifierValue)) == 1


def test_bad_custom_values_are_refused(client, db, world):
    login(client, "ann")
    assert add_custom(client, "Redux", qualifier="nope").status_code == 404
    assert add_custom(client, "!!!").status_code == 422
    assert add_custom(client, "x" * 41).status_code == 422
    assert add_custom(client, "Redux", [" "]).status_code == 422
    # An alias that is another value's spelling is refused.
    r = add_custom(client, "Redux", ["Extended Cut"])
    assert r.status_code == 409 and "Extended" in r.json()["detail"]
    assert db.scalar(select(func.count()).select_from(CustomQualifierValue)) == 0


def test_applying_a_profile_keeps_custom_values_and_their_claims(client, db, world):
    login(client, "ann")
    assert add_custom(client, "Redux").status_code == 201
    redux = add_claim(db, world["ann"], "cut=redux|res=1080p")
    change = use(db, {**QUALIFIED, "attributes": [RES], "variants": [{"res": "1080p"}]})
    assert change.review == []
    assert db.get(Claim, redux).variant_key == "cut=redux|res=1080p"
    # The stored version never holds the custom value.
    stored = db.scalar(select(VariantProfile).order_by(VariantProfile.version.desc()))
    assert "redux" not in str(stored.definition)
    # Dropping the qualifier sends the claim to review like any value.
    change = use(db, BASE)
    assert [(i.claim_id, i.reason) for i in change.review] == [(redux, "not_in_profile")]


def test_a_manager_adding_the_same_cut_takes_over(db, world):
    db.add(CustomQualifierValue(qualifier_key="cut", value_key="redux", label="Redux", aliases=[]))
    db.commit()
    assert current_profile(db).custom == {("cut", "redux")}
    taken = {**CUT, "values": [*CUT["values"], {"key": "redux", "label": "Redux"}]}
    use(db, {**BASE, "qualifiers": [taken]})
    p = current_profile(db)
    assert p.custom == frozenset()
    assert [v.key for v in p.qualifiers["cut"].values].count("redux") == 1


def test_read_api_claims_split_attributes_on_request(client, db, world):
    add_claim(db, world["ann"], "extra=imax|res=2160p")
    add_claim(db, world["ann"], "res=1080p")
    add_claim(db, world["ann"], "old=thing|res=1080p")  # no longer in the profile
    login(client, "ann")
    token = client.post("/api/account/tokens", json={"name": "t"}).json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    plain = client.get("/api/v1/claims", headers=headers).json()["items"]
    assert all("attributes" not in c and "qualifiers" not in c for c in plain)

    items = client.get("/api/v1/claims?include=attributes", headers=headers).json()["items"]
    by_key = {c["variant_key"]: c for c in items}
    imax = by_key["extra=imax|res=2160p"]
    assert imax["variant_label"] == "2160p · IMAX"
    assert imax["attributes"] == [
        {"key": "res", "label": "Resolution", "value": "2160p", "value_label": "2160p"}
    ]
    assert imax["qualifiers"] == [
        {"key": "extra", "label": "Extra", "value": "imax", "value_label": "IMAX"}
    ]
    assert by_key["res=1080p"]["qualifiers"] == []
    odd = by_key["old=thing|res=1080p"]
    assert [p["key"] for p in odd["attributes"]] == ["res", "old"]
    assert odd["attributes"][1]["value_label"] == "thing"

    bad = client.get("/api/v1/claims?include=nope", headers=headers)
    assert bad.status_code == 422
