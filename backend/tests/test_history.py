"""Milestone 2.5: Suggestions (has-variant, hide, undo) and claim history."""

import pytest
from sqlalchemy import delete

from enc0re.models import (
    CatalogEpisodeGroupPart,
    CatalogGenre,
    CatalogSeason,
    CatalogTitle,
    CatalogTitleGenre,
    Release,
)
from tests.conftest import login, make_user

V1080, V2160 = "res=1080p", "res=2160p"


@pytest.fixture
def catalog(db):
    db.add_all(
        [
            CatalogTitle(
                media_type="tv",
                tmdb_id=1,
                title="Show One",
                popularity=9.0,
                poster_path="/one.jpg",
                imdb_id="tt0000001",
            ),
            CatalogSeason(series_id=1, season_number=1),
            CatalogSeason(series_id=1, season_number=2),
            CatalogTitle(media_type="movie", tmdb_id=1, title="Movie One", popularity=5.0),
            CatalogTitle(media_type="movie", tmdb_id=2, title="Movie Two", popularity=4.0),
            # Season 1 has a 1080p release, so it is a "has 1080p, needs 2160p" suggestion.
            Release(
                media_type="tv", tmdb_id=1, season_number=1, variant_key=V1080, title_snapshot="r"
            ),
        ]
    )
    db.commit()


def units(r):
    assert r.status_code == 200, r.text
    return [(i["tmdb_id"], i["season_number"]) for i in r.json()["items"]]


def test_has_variant_suggestions(client, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    params = {"media_type": "tv", "variant": V2160}
    assert units(client.get("/api/suggestions", params=params)) == [(1, 1), (1, 2)]
    has = client.get("/api/suggestions", params={**params, "has_variant": V1080})
    assert units(has) == [(1, 1)]
    same = client.get("/api/suggestions", params={**params, "has_variant": V2160})
    assert same.status_code == 422
    bad = client.get("/api/suggestions", params={**params, "has_variant": "res=8k"})
    assert bad.status_code == 422


def test_hide_and_undo_is_per_member(client, db, catalog):
    make_user(db, "ann")
    make_user(db, "bob")
    login(client, "ann")
    params = {"media_type": "movie", "variant": V1080}
    work = {"media_type": "movie", "tmdb_id": 1, "variant_key": V1080}

    assert client.post("/api/suggestions/hide", json=work).status_code == 204
    assert client.post("/api/suggestions/hide", json=work).status_code == 204  # idempotent
    assert units(client.get("/api/suggestions", params=params)) == [(2, None)]
    hidden = client.get("/api/suggestions/hidden").json()
    assert [(h["tmdb_id"], h["title"]) for h in hidden] == [(1, "Movie One")]
    # Hidden for 1080p only; still suggested for 2160p.
    assert (1, None) in units(client.get("/api/suggestions", params={**params, "variant": V2160}))

    client.cookies.clear()
    login(client, "bob")
    assert units(client.get("/api/suggestions", params=params)) == [(1, None), (2, None)]

    client.cookies.clear()
    login(client, "ann")
    assert client.post("/api/suggestions/unhide", json=work).status_code == 204
    assert units(client.get("/api/suggestions", params=params)) == [(1, None), (2, None)]
    assert client.get("/api/suggestions/hidden").json() == []


def test_suggestions_exclude_claimed_work(client, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    client.post("/api/claims", json={"media_type": "movie", "tmdb_id": 2, "variant_key": V1080})
    params = {"media_type": "movie", "variant": V1080}
    assert units(client.get("/api/suggestions", params=params)) == [(1, None)]


def test_history_lists_every_state(client, db, catalog):
    make_user(db, "ann")
    make_user(db, "boss", role="manager")
    login(client, "ann")
    first = client.post(
        "/api/claims", json={"media_type": "movie", "tmdb_id": 1, "variant_key": V1080}
    ).json()["id"]
    client.post(f"/api/claims/{first}/cancel", json={})
    second = client.post(
        "/api/claims", json={"media_type": "movie", "tmdb_id": 2, "variant_key": V1080}
    ).json()["id"]

    page = client.get("/api/claims/history").json()
    assert page["total"] == 2
    assert [(c["id"], c["state"]) for c in page["items"]] == [
        (second, "active"),
        (first, "canceled"),
    ]
    only = client.get("/api/claims/history", params={"state": "canceled"}).json()
    assert [c["id"] for c in only["items"]] == [first]

    client.cookies.clear()
    login(client, "boss")
    assert client.get("/api/claims/history").json()["total"] == 0  # boss has none
    assert client.get("/api/claims/history", params={"everyone": True}).json()["total"] == 2
    assert client.get("/api/claims/history", params={"member": "ANN"}).json()["total"] == 2
    paged = client.get("/api/claims/history", params={"everyone": True, "page_size": 1, "page": 2})
    assert [c["id"] for c in paged.json()["items"]] == [first]


def test_claim_detail_has_events_with_actors(client, db, catalog):
    make_user(db, "ann")
    make_user(db, "boss", role="manager")
    login(client, "ann")
    cid = client.post(
        "/api/claims", json={"media_type": "movie", "tmdb_id": 1, "variant_key": V1080}
    ).json()["id"]
    client.cookies.clear()
    login(client, "boss")
    client.post(f"/api/claims/{cid}/cancel", json={"reason": "Stale"})

    detail = client.get(f"/api/claims/{cid}").json()
    assert [(e["kind"], e["actor"], e["reason"]) for e in detail["events"]] == [
        ("created", "ann", None),
        ("canceled", "boss", "Stale"),
    ]
    assert client.get("/api/claims/9999").status_code == 404


def test_title_history_lists_episode_groups(client, db, catalog):
    """Decision 0002: TMDB's other season orders are shown for members to pick from."""

    def part(pid, group, gtype, gname, order, name, first, last):
        return CatalogEpisodeGroupPart(
            part_id=pid,
            series_id=1,
            group_id=group,
            group_name=gname,
            group_type=gtype,
            part_order=order,
            name=name,
            episode_count=last - first + 1,
            first_season_number=1,
            first_episode_number=first,
            last_season_number=1,
            last_episode_number=last,
        )

    db.add_all(
        [
            part("p2", "g6", 6, "Seasons", 2, "Season 2", 29, 38),
            part("p1", "g6", 6, "Seasons", 1, "Season 1", 1, 28),
            part("a1", "g5", 5, "Story Arcs", 1, "Arc 1", 1, 6),
            # Another series' group stays out.
            CatalogEpisodeGroupPart(part_id="x", series_id=2, group_id="gx", part_order=1),
        ]
    )
    db.commit()
    make_user(db, "ann")
    login(client, "ann")
    groups = client.get("/api/titles/tv/1/history").json()["episode_groups"]
    assert [(g["name"], g["type"], [p["name"] for p in g["parts"]]) for g in groups] == [
        ("Story Arcs", 5, ["Arc 1"]),
        ("Seasons", 6, ["Season 1", "Season 2"]),
    ]
    s2 = groups[1]["parts"][1]
    assert (s2["part_order"], s2["episode_count"], s2["first_episode_number"]) == (2, 10, 29)
    # Movies never have groups, even with an overlapping TMDB ID.
    assert client.get("/api/titles/movie/1/history").json()["episode_groups"] == []


def test_title_history_carries_the_header_details(client, db, catalog):
    show = db.get(CatalogTitle, ("tv", 1))
    show.overview, show.tagline, show.vote_average = "A plot.", "A line.", 8.25
    show.vote_count, show.status, show.episode_count = 1200, "Returning Series", 24
    db.add_all(
        [
            CatalogGenre(media_type="tv", id=18, name="Drama"),
            CatalogGenre(media_type="tv", id=9, name="Animation"),
            CatalogGenre(media_type="movie", id=18, name="Comedy"),
            CatalogTitleGenre(media_type="tv", genre_id=18, tmdb_id=1),
            CatalogTitleGenre(media_type="tv", genre_id=9, tmdb_id=1),
        ]
    )
    db.commit()
    make_user(db, "ann")
    login(client, "ann")

    h = client.get("/api/titles/tv/1/history").json()
    assert (h["overview"], h["tagline"], h["vote_average"], h["vote_count"]) == (
        "A plot.",
        "A line.",
        8.25,
        1200,
    )
    assert (h["status"], h["episode_count"], h["runtime"]) == ("Returning Series", 24, None)
    # Sorted by name, and only this media type's genre names.
    assert h["genres"] == ["Animation", "Drama"]
    bare = client.get("/api/titles/movie/1/history").json()
    assert bare["overview"] is None and bare["genres"] == []


def test_title_history_survives_catalog_removal(client, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    for season in (2, 1):
        client.post(
            "/api/claims",
            json={"media_type": "tv", "tmdb_id": 1, "season_number": season, "variant_key": V2160},
        )

    h = client.get("/api/titles/tv/1/history").json()
    assert h["title"] == "Show One" and h["in_catalog"] is True
    assert h["episode_groups"] == []
    assert [(s["season_number"], s["listed"]) for s in h["seasons"]] == [(1, True), (2, True)]
    assert h["poster_path"] == "/one.jpg" and h["imdb_id"] == "tt0000001"
    assert [c["season_number"] for c in h["claims"]] == [1, 2]
    assert [r["season_number"] for r in h["releases"]] == [1]
    assert h["claims"][0]["events"][0]["kind"] == "created"

    db.execute(delete(CatalogSeason))
    db.execute(delete(CatalogTitle))
    db.commit()
    gone = client.get("/api/titles/tv/1/history").json()
    assert gone["title"] == "Show One" and gone["in_catalog"] is False
    assert len(gone["claims"]) == 2
    # Its claimed seasons stay, now unlisted.
    assert [(s["season_number"], s["listed"]) for s in gone["seasons"]] == [(1, False), (2, False)]
    assert gone["poster_path"] is None

    assert client.get("/api/titles/movie/999/history").status_code == 404


def test_history_search_type_and_sort(client, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    ids = {}
    for tmdb_id in (1, 2):
        ids[tmdb_id] = client.post(
            "/api/claims", json={"media_type": "movie", "tmdb_id": tmdb_id, "variant_key": V1080}
        ).json()["id"]
    items = client.get("/api/claims/history").json()["items"]
    first_title = next(c["title"] for c in items if c["id"] == ids[1])

    def got(**params):
        return [c["id"] for c in client.get("/api/claims/history", params=params).json()["items"]]

    assert got(sort="oldest") == [ids[1], ids[2]]
    assert got(q=first_title.upper()) == [ids[1]]
    assert got(q="%") == []  # wildcards are literal
    assert got(media_type="tv") == []
    assert got(media_type="movie", sort="title") == sorted(
        ids.values(), key=lambda i: next(c["title"].lower() for c in items if c["id"] == i)
    )
