"""Blocked titles (docs/scope/blocked-titles.md)."""

import pytest
from sqlalchemy import select

from enc0re.blocks import MAX_REASON, set_block
from enc0re.models import Claim, TitleBlock
from enc0re.settings import set_setting
from tests.conftest import login, make_user
from tests.test_api_tokens import MOVIE, SEASON, bearer, catalog, new_token  # noqa: F401
from tests.test_completion import claim_id, sighting  # noqa: F401
from tests.test_releases import add_source, match

S1 = {**SEASON, "season_number": 1}


@pytest.fixture
def boss(client, db, catalog):  # noqa: F811
    user = make_user(db, "boss", role="manager")
    make_user(db, "ann")
    login(client, "boss")
    return user


def switch(client, username):
    client.cookies.clear()
    client.headers.pop("X-CSRF-Token", None)
    login(client, username)


def block(client, season=None, media_type="tv", reason="No usable source.", tmdb_id=100):
    return client.put(
        "/api/blocks",
        json={
            "media_type": media_type,
            "tmdb_id": tmdb_id,
            "season_number": season,
            "reason": reason,
        },
    )


def check(client, work):
    params = {k: v for k, v in work.items() if v is not None}
    r = client.get("/api/claims/check", params=params)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- claims


def test_whole_title_block_stops_every_season_and_variant(client, db, boss):
    r = block(client)
    assert r.status_code == 200, r.text
    assert r.json()["block"]["season_number"] is None and r.json()["active_claims"] == 0

    switch(client, "ann")
    for work in (SEASON, S1, {**SEASON, "variant_key": "res=2160p"}):
        elig = check(client, work)
        assert elig["blocked"] == "title_blocked"
        assert elig["blocked_message"] == "No usable source."
        r = client.post("/api/claims", json=work)
        assert r.status_code == 409
        assert r.json()["detail"] == {"code": "title_blocked", "message": "No usable source."}
    # The movie with the same TMDB ID is another title.
    assert client.post("/api/claims", json=MOVIE).status_code == 201


def test_season_block_stops_that_season_only(client, db, boss):
    assert block(client, season=2).status_code == 200
    switch(client, "ann")
    assert client.post("/api/claims", json=SEASON).json()["detail"]["code"] == "title_blocked"
    assert client.post("/api/claims", json=S1).status_code == 201


def test_block_comes_before_other_rules(client, db, boss):
    switch(client, "ann")
    assert client.post("/api/claims", json=SEASON).status_code == 201
    switch(client, "boss")
    r = block(client, season=2)
    assert r.json()["active_claims"] == 1
    # Taken and blocked: the block is what the dialog shows.
    assert check(client, SEASON)["blocked"] == "title_blocked"


def test_unblock_allows_claims_again(client, db, boss):
    block_id = block(client, media_type="movie").json()["block"]["id"]
    assert check(client, MOVIE)["blocked"] == "title_blocked"
    assert client.delete(f"/api/blocks/{block_id}").status_code == 204
    assert check(client, MOVIE)["blocked"] is None
    assert client.delete(f"/api/blocks/{block_id}").status_code == 404


def test_active_claims_stay_and_renew(client, db, boss):
    set_setting(db, "claims.lifetime_days", 30)
    db.commit()
    switch(client, "ann")
    claimed = client.post("/api/claims", json=SEASON).json()
    switch(client, "boss")
    block(client)
    switch(client, "ann")
    assert db.get(Claim, claimed["id"]).state == "active"
    r = client.post(f"/api/claims/{claimed['id']}/renew")
    assert r.status_code == 200, r.text


def test_a_sighting_still_completes_an_active_claim(db, claim_id):  # noqa: F811
    boss = make_user(db, "boss", role="manager")
    set_block(db, boss, "tv", 1399, None, "Skip it.")
    db.commit()
    d = match(db, sighting(db, add_source(db, "tracker")))
    assert d.reason == "completed"
    assert db.get(Claim, claim_id).state == "completed"


# ---------------------------------------------------------------- managing


def test_blocking_twice_updates_the_reason(client, db, boss):
    first = block(client, season=2).json()["block"]
    second = block(client, season=2, reason="  Another group asked.  ").json()["block"]
    assert second["id"] == first["id"] and second["reason"] == "Another group asked."
    assert second["blocked_at"] == first["blocked_at"]
    # A whole-title block is a separate row from a season block.
    assert block(client).json()["block"]["id"] != first["id"]
    assert len(db.scalars(select(TitleBlock)).all()) == 2


def test_validation(client, db, boss):
    assert block(client, reason="   ").status_code == 422
    assert block(client, reason="x" * (MAX_REASON + 1)).status_code == 422
    assert block(client, reason="x" * MAX_REASON).status_code == 200
    assert block(client, media_type="movie", season=1).status_code == 422
    assert block(client, tmdb_id=424242).status_code == 404
    assert block(client, media_type="book").status_code == 422
    # A season TMDB doesn't list can be blocked (decision 0002).
    assert block(client, season=7).status_code == 200


def test_list(client, db, boss):
    block(client, season=2)
    block(client, media_type="movie", reason="Bad master.")
    switch(client, "ann")
    client.post("/api/claims", json=SEASON)  # blocked, so no claim
    client.post("/api/claims", json=S1)
    switch(client, "boss")
    page = client.get("/api/blocks").json()
    assert page["total"] == 2
    movie, season = page["items"]  # newest first
    assert movie["title"] == "The Movie" and movie["reason"] == "Bad master."
    assert movie["blocked_by"] == "boss" and movie["active_claims"] == 0
    assert season["title"] == "The Show" and season["season_number"] == 2
    assert season["active_claims"] == 0  # ann's claim is on season 1
    block(client)  # the whole series covers season 1
    assert client.get("/api/blocks").json()["items"][0]["active_claims"] == 1
    last = client.get("/api/blocks?page=2&page_size=2").json()["items"]
    assert [b["season_number"] for b in last] == [2]  # the oldest


def test_permissions(client, db, boss):
    block_id = block(client).json()["block"]["id"]
    switch(client, "ann")
    assert block(client).status_code == 403
    assert client.delete(f"/api/blocks/{block_id}").status_code == 403
    assert client.get("/api/blocks").status_code == 403
    client.cookies.clear()
    assert client.get("/api/blocks").status_code == 401


# ---------------------------------------------------------------- where blocks show


def test_title_page_shows_blocks_to_members(client, db, boss):
    block(client, season=2, reason="Season 2 later.")
    block(client)
    switch(client, "ann")
    blocks = client.get("/api/titles/tv/100/history").json()["blocks"]
    assert [(b["season_number"], b["reason"]) for b in blocks] == [
        (None, "No usable source."),
        (2, "Season 2 later."),
    ]
    assert client.get("/api/titles/movie/100/history").json()["blocks"] == []


def test_browse_and_suggestions(client, db, boss):
    block(client, season=2, reason="Later.")
    switch(client, "ann")
    q = "media_type=tv&variant=res=1080p"
    needs = client.get(f"/api/browse?{q}").json()["items"]
    assert [i["season_number"] for i in needs] == [1]
    everything = client.get(f"/api/browse?{q}&availability=all").json()["items"]
    assert {i["season_number"]: i["blocked_reason"] for i in everything} == {1: None, 2: "Later."}
    assert {i["season_number"]: i["state"] for i in everything} == {1: "open", 2: "open"}
    suggested = client.get(f"/api/suggestions?{q}").json()["items"]
    assert [i["season_number"] for i in suggested] == [1]
    grouped = client.get(f"/api/suggestions?{q}&group=series").json()
    assert grouped["total"] == 1 and [i["season_number"] for i in grouped["items"]] == [1]

    switch(client, "boss")
    block(client, reason="All of it.")
    switch(client, "ann")
    assert client.get(f"/api/suggestions?{q}&group=series").json()["total"] == 0
    everything = client.get(f"/api/browse?{q}&availability=all").json()["items"]
    # The whole-title block is shown first.
    assert {i["blocked_reason"] for i in everything} == {"All of it."}


def test_read_api_lists_blocks_without_who(client, db, boss):
    block(client, season=2)
    token = new_token(client)["token"]
    client.cookies.clear()
    body = client.get("/api/v1/titles/tv/100", headers=bearer(token)).json()
    assert len(body["blocks"]) == 1
    assert set(body["blocks"][0]) == {"season_number", "reason", "blocked_at"}
    assert body["blocks"][0]["season_number"] == 2
