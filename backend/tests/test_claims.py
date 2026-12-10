"""Milestone 2.3: claim creation, rules, races, and cancellation."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from enc0re.models import CatalogSeason, CatalogTitle, Claim, Release
from enc0re.variants import ProfileDef, apply_profile
from tests.conftest import PASSWORD, login, make_user

MOVIE = {"media_type": "movie", "tmdb_id": 100, "variant_key": "res=1080p"}
SEASON = {"media_type": "tv", "tmdb_id": 100, "season_number": 2, "variant_key": "res=1080p"}


@pytest.fixture
def catalog(db):
    # Movie 100 and series 100 share a TMDb ID on purpose.
    db.add_all(
        [
            CatalogTitle(media_type="movie", tmdb_id=100, title="The Movie"),
            CatalogTitle(media_type="tv", tmdb_id=100, title="The Show"),
            CatalogSeason(series_id=100, season_number=1, name="Season 1"),
            CatalogSeason(series_id=100, season_number=2, name="Season 2"),
        ]
        + [CatalogTitle(media_type="movie", tmdb_id=200 + i, title=f"Filler {i}") for i in range(6)]
    )
    db.commit()


def as_member(client, db, name="ann", role="member"):
    make_user(db, name, role=role)
    login(client, name)


def claim(client, body, **extra):
    return client.post("/api/claims", json={**body, **extra})


# ---------------------------------------------------------------- create


def test_claim_movie_and_season_independently(client, db, catalog):
    as_member(client, db)
    m = claim(client, MOVIE)
    assert m.status_code == 201, m.text
    assert m.json()["title"] == "The Movie" and m.json()["season_number"] is None
    s = claim(client, SEASON)
    assert s.status_code == 201
    assert s.json()["title"] == "The Show" and s.json()["season_number"] == 2
    # Separate variants stay independently claimable.
    assert claim(client, MOVIE, variant_key="res=2160p").status_code == 201
    assert [c["variant_label"] for c in client.get("/api/me/claims").json()] == [
        "2160p",
        "1080p",
        "1080p",
    ]


def test_second_claim_on_same_work_returns_owner(client, db, catalog):
    as_member(client, db)
    assert claim(client, MOVIE).status_code == 201
    client.cookies.clear()
    as_member(client, db, "bob")
    r = claim(client, MOVIE)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "taken"
    assert r.json()["detail"]["owner"] == "ann"


def test_concurrent_claims_yield_one_owner(client, db, catalog):
    from enc0re.web.app import create_app

    names = [f"racer{i}" for i in range(6)]
    for n in names:
        make_user(db, n)

    def attempt(name: str) -> tuple[int, str | None]:
        with TestClient(create_app()) as c:
            login(c, name, PASSWORD)
            r = c.post("/api/claims", json=SEASON)
            return r.status_code, (
                r.json()["detail"].get("owner") if r.status_code == 409 else name
            )

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(attempt, names))

    assert sorted(code for code, _ in results) == [201, 409, 409, 409, 409, 409]
    winner = next(who for code, who in results if code == 201)
    assert {who for _, who in results} == {winner}  # every loser was told the winner
    assert db.scalar(select(Claim.id).where(Claim.state == "active")) is not None


def test_limit_holds_under_parallel_requests(client, db, catalog):
    from enc0re.web.app import create_app

    as_member(client, db, "boss", role="admin")
    assert client.patch("/api/group", json={"active_limit": 2}).status_code == 200
    make_user(db, "greedy")
    with TestClient(create_app()) as c:
        login(c, "greedy", PASSWORD)
        headers = dict(c.headers)
        cookies = dict(c.cookies)

    def attempt(i: int) -> int:
        with TestClient(create_app(), headers=headers, cookies=cookies) as c:
            body = {"media_type": "movie", "tmdb_id": 200 + i, "variant_key": "res=1080p"}
            return c.post("/api/claims", json=body).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        codes = list(pool.map(attempt, range(6)))
    assert sorted(codes) == [201, 201, 409, 409, 409, 409]


def test_limit_and_unlimited(client, db, catalog):
    as_member(client, db, "boss", role="admin")
    client.patch("/api/group", json={"active_limit": 1})
    assert claim(client, MOVIE).status_code == 201
    r = claim(client, SEASON)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "limit_reached"
    # Omitting the field leaves it alone; null removes the limit.
    assert client.patch("/api/group", json={"name": "G"}).json()["active_limit"] == 1
    assert client.patch("/api/group", json={"active_limit": None}).json()["active_limit"] is None
    assert claim(client, SEASON).status_code == 201


def test_existing_release_warns_then_blocks(client, db, catalog):
    db.add(Release(media_type="movie", tmdb_id=100, variant_key="res=1080p", title_snapshot="x"))
    db.commit()
    as_member(client, db, "boss", role="admin")

    check = client.get("/api/claims/check", params=MOVIE).json()
    assert check["needs_confirmation"] is True and check["blocked"] is None
    assert len(check["releases"]) == 1

    r = claim(client, MOVIE)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "confirm_release"
    assert claim(client, MOVIE, confirm=True).status_code == 201

    client.patch("/api/group", json={"existing_release_rule": "block"})
    db.add(
        Release(
            media_type="tv",
            tmdb_id=100,
            season_number=2,
            variant_key="res=1080p",
            title_snapshot="y",
        )
    )
    db.commit()
    assert client.get("/api/claims/check", params=SEASON).json()["blocked"] == "release_exists"
    r = claim(client, SEASON, confirm=True)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "release_exists"
    # A release of the other variant does not count.
    assert claim(client, SEASON, variant_key="res=2160p").status_code == 201


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({**MOVIE, "variant_key": "res=720p"}, 422, "unknown_variant"),
        ({**MOVIE, "tmdb_id": 999}, 404, "not_in_catalog"),
        ({**SEASON, "tmdb_id": 999}, 404, "not_in_catalog"),
        ({**SEASON, "season_number": 9}, 409, "season_not_listed"),
        ({**MOVIE, "season_number": 1}, 422, "bad_scope"),
        ({**SEASON, "season_number": None}, 422, "bad_scope"),
    ],
)
def test_invalid_work_is_rejected(client, db, catalog, body, status, code):
    as_member(client, db)
    r = claim(client, body)
    assert r.status_code == status
    assert r.json()["detail"]["code"] == code


def test_unlisted_season_needs_confirmation(client, db, catalog):
    """Decision 0002: a season TMDB doesn't list is claimable once confirmed."""
    as_member(client, db)
    unlisted = {**SEASON, "season_number": 5}
    check = client.get("/api/claims/check", params=unlisted).json()
    assert check["blocked"] is None
    assert check["season_listed"] is False and check["listed_seasons"] == [1, 2]
    assert check["unlisted_message"].startswith("TMDB lists seasons 1–2. Claim Season 5 anyway?")
    listed = client.get("/api/claims/check", params=SEASON).json()
    assert listed["season_listed"] is True and listed["unlisted_message"] is None
    movie = client.get("/api/claims/check", params=MOVIE).json()
    assert movie["season_listed"] is True and movie["listed_seasons"] is None

    r = claim(client, unlisted)
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "season_not_listed"
    assert r.json()["detail"]["listed_seasons"] == [1, 2]
    # Confirming an existing release doesn't confirm the season.
    assert claim(client, unlisted, confirm=True).json()["detail"]["code"] == "season_not_listed"
    r = claim(client, unlisted, confirm_unlisted=True)
    assert r.status_code == 201 and r.json()["season_number"] == 5
    # The other rules still apply to it.
    client.cookies.clear()
    as_member(client, db, "bob")
    r = claim(client, unlisted, confirm_unlisted=True)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "taken"
    # Confirming a listed season is harmless.
    assert claim(client, SEASON, confirm_unlisted=True).status_code == 201


def test_unlisted_season_shows_on_browse_and_title_page(client, db, catalog):
    as_member(client, db)
    cid = claim(client, {**SEASON, "season_number": 7}, confirm_unlisted=True).json()["id"]
    browse = client.get(
        "/api/browse", params={"media_type": "tv", "variant": "res=1080p", "availability": "all"}
    ).json()
    rows = [(i["season_number"], i["listed"], i["state"]) for i in browse["items"]]
    assert rows == [(1, True, "open"), (2, True, "open"), (7, False, "claimed")]
    movies = client.get("/api/browse", params={"media_type": "movie", "variant": "res=1080p"})
    assert {i["listed"] for i in movies.json()["items"]} == {None}

    # Canceled, it stays visible: its history is on the title page.
    client.post(f"/api/claims/{cid}/cancel", json={})
    h = client.get("/api/titles/tv/100/history").json()
    assert [(s["season_number"], s["listed"], s["name"]) for s in h["seasons"]] == [
        (1, True, "Season 1"),
        (2, True, "Season 2"),
        (7, False, None),
    ]
    needs = client.get("/api/browse", params={"media_type": "tv", "variant": "res=1080p"})
    assert [i["season_number"] for i in needs.json()["items"]] == [1, 2, 7]


@pytest.mark.parametrize("season", [-1, 10000])
def test_season_number_range(client, db, catalog, season):
    as_member(client, db)
    assert claim(client, {**SEASON, "season_number": season}).status_code == 422
    params = {**SEASON, "season_number": season}
    assert client.get("/api/claims/check", params=params).status_code == 422


@pytest.mark.parametrize(
    ("numbers", "text"),
    [
        ([], "TMDB lists no seasons for this series"),
        ([0], "TMDB lists no seasons for this series"),
        ([1], "TMDB lists season 1"),
        ([0, 1, 2, 3], "TMDB lists seasons 1–3"),
        ([1, 2, 4, 6, 7], "TMDB lists seasons 1–2, 4, 6–7"),
    ],
)
def test_describe_seasons(numbers, text):
    from enc0re.claiming import describe_seasons

    assert describe_seasons(numbers) == text


def test_season_only_group(client, db, catalog):
    as_member(client, db, "boss", role="admin")
    client.patch("/api/group", json={"scopes": ["season"]})
    r = claim(client, MOVIE)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "scope_disabled"
    assert claim(client, SEASON).status_code == 201


def test_claim_uses_current_profile_version(client, db, catalog):
    apply_profile(
        db,
        ProfileDef.model_validate(
            {
                "attributes": [
                    {
                        "key": "res",
                        "label": "Res",
                        "values": [{"key": "1080p", "label": "1080p"}],
                    }
                ],
                "variants": [{"res": "1080p"}],
            }
        ),
        None,
    )
    db.commit()
    as_member(client, db)
    assert (
        claim(client, MOVIE, variant_key="res=2160p").json()["detail"]["code"] == "unknown_variant"
    )
    assert claim(client, MOVIE).status_code == 201
    assert db.scalar(select(Claim.profile_version)) == 2


# ---------------------------------------------------------------- cancel


def test_owner_cancels_and_work_frees_up(client, db, catalog):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]
    r = client.post(f"/api/claims/{cid}/cancel", json={})
    assert r.status_code == 200
    assert r.json()["state"] == "canceled" and r.json()["closed_at"]
    assert client.get("/api/me/claims").json() == []
    # History stays; the variant is claimable again.
    again = claim(client, MOVIE)
    assert again.status_code == 201
    assert db.scalar(select(Claim.state).where(Claim.id == cid)) == "canceled"
    r = client.post(f"/api/claims/{cid}/cancel", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_active"


def test_cancel_permissions(client, db, catalog):
    as_member(client, db)
    cid = claim(client, MOVIE).json()["id"]

    client.cookies.clear()
    as_member(client, db, "bob")
    r = client.post(f"/api/claims/{cid}/cancel", json={"reason": "mine now"})
    assert r.status_code == 403

    client.cookies.clear()
    as_member(client, db, "boss", role="manager")
    r = client.post(f"/api/claims/{cid}/cancel", json={})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "reason_required"
    r = client.post(f"/api/claims/{cid}/cancel", json={"reason": "  Inactive for months  "})
    assert r.status_code == 200
    assert r.json()["close_reason"] == "Inactive for months"

    assert client.post("/api/claims/9999/cancel", json={}).status_code == 404


def test_claims_require_login(client, db, catalog):
    r = client.post("/api/claims", json=MOVIE, headers={"X-CSRF-Token": "anonymous"})
    assert r.status_code == 401


def test_claims_carry_the_title_poster(client, db):
    db.add(
        CatalogTitle(media_type="movie", tmdb_id=4242, title="Poster Movie", poster_path="/p.jpg")
    )
    db.add(CatalogTitle(media_type="movie", tmdb_id=4243, title="No Poster"))
    db.commit()
    make_user(db, "ann")
    login(client, "ann")
    for tmdb_id in (4242, 4243):
        body = {"media_type": "movie", "tmdb_id": tmdb_id, "variant_key": "res=1080p"}
        assert client.post("/api/claims", json=body).status_code == 201
    posters = {c["tmdb_id"]: c["poster_path"] for c in client.get("/api/me/claims").json()}
    assert posters == {4242: "/p.jpg", 4243: None}
