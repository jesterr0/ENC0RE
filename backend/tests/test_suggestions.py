from datetime import timedelta

from sqlalchemy import text

from enc0re.catalog.sync import refresh_catalog
from enc0re.models import CatalogTitle, Claim, Release, SuggestionRemovalRequest, TitleBlock
from enc0re.models.catalog import CatalogMovieAvailability
from enc0re.variants import current_profile
from enc0re.web.routes import suggestions
from tests.conftest import login, make_user
from tests.test_completion import source as release_source
from tests.test_request_views import req


def test_ranked_movies_require_readiness_and_a_catalog_gap(client, db):
    member = make_user(db, "member")
    login(client, "member")
    # The database's date: the readiness check compares with CURRENT_DATE, which
    # differs from the local date for part of the day outside UTC.
    today = db.scalar(text("SELECT CURRENT_DATE"))
    variant = sorted(current_profile(db).keys)[0]
    for i in range(1, 12):
        db.add(
            CatalogTitle(
                media_type="movie",
                tmdb_id=i,
                title=f"Movie {i}",
                popularity=i,
                vote_count=1 if i == 11 else 100,
                poster_path="/poster",
                runtime=90,
            )
        )
        if i != 5:
            db.add(
                CatalogMovieAvailability(
                    tmdb_id=i,
                    digital_on=today + timedelta(days={2: -2, 3: -1, 4: 1}.get(i, -150)),
                )
            )
    src = release_source(db, "tracker")
    db.add_all(
        [
            Release(
                media_type="movie",
                tmdb_id=6,
                variant_key=variant,
                title_snapshot="Released",
            ),
            Claim(
                member_id=member.id,
                media_type="movie",
                tmdb_id=7,
                variant_key=variant,
                title_snapshot="Claimed",
                state="active",
            ),
            TitleBlock(media_type="movie", tmdb_id=8, reason="Blocked"),
            SuggestionRemovalRequest(
                tmdb_id=9, title="Removed", reason="Removed", decision="approved"
            ),
        ]
    )
    db.commit()
    req(db, src, 1, tmdb=1, variant=variant)
    req(db, src, 2, tmdb=4, variant=variant)  # Request ahead of the source release.
    req(db, src, 3, tmdb=10, variant="disabled-variant")

    result = client.get("/api/suggestions", params={"media_type": "movie", "page_size": 3})
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["total"] == 4
    assert [(i["tmdb_id"], i["reason"]) for i in data["items"]] == [
        (1, "requested"),
        (3, "recent"),
        (2, "recent"),
    ]
    assert data["items"][0]["requested_variant"] == variant
    assert data["items"][1]["evidence"] == "digital"
    backfill = client.get("/api/suggestions?media_type=movie&page_size=3&page=2").json()
    assert [(i["tmdb_id"], i["reason"]) for i in backfill["items"]] == [(10, "missing")]
    requested = client.get("/api/suggestions?media_type=movie&requested_only=true").json()
    assert requested["total"] == 1
    assert client.get("/api/suggestions?media_type=movie&page=10").json()["total"] == 4


def test_sync_and_queue_group_only_ready_seasons(client, db, source):
    make_user(db, "member")
    login(client, "member")
    source.execute("""
        INSERT INTO movie (id, title, runtime, poster_path, vote_count) VALUES
            (1, 'Cinema only', 120, '/movie', 100), (2, 'Digital', 120, '/movie', 100);
        INSERT INTO movie_release_dates (id, movie_id, type, release_date) VALUES
            (1, 1, 3, CURRENT_DATE - 30), (2, 2, 4, CURRENT_DATE - 2),
            (3, 2, 4, CURRENT_DATE - 1), (4, 2, 5, CURRENT_DATE + 30);
        INSERT INTO series_last_episode_to_air VALUES
            (101, 2, 10, 'finale', CURRENT_DATE - 3),
            (201, 1, 10, 'finale', CURRENT_DATE - 2),
            (301, 1, 5, 'standard', CURRENT_DATE - 1);
        INSERT INTO series_next_episode_to_air VALUES (202, 1);
        INSERT INTO series (id, name, vote_count, poster_path, popularity,
                            last_episode_to_air_id, next_episode_to_air_id) VALUES
            (1, 'Two seasons', 100, '/series', 1, 101, NULL),
            (2, 'Split season', 100, '/series', 10, 201, 202),
            (3, 'Currently airing', 100, '/series', 10, 301, NULL),
            (4, 'Future season', 100, '/series', 10, NULL, NULL);
        INSERT INTO series_seasons (id, series_id, season_number, episode_count, air_date) VALUES
            (11, 1, 1, 10, CURRENT_DATE - 500), (12, 1, 2, 10, CURRENT_DATE - 100),
            (21, 2, 1, 10, CURRENT_DATE - 100), (31, 3, 1, 10, CURRENT_DATE - 30),
            (41, 4, 1, 10, CURRENT_DATE + 1)
    """)
    source.commit()
    refresh_catalog()
    movie = client.get("/api/suggestions?media_type=movie").json()["items"]
    assert [(i["tmdb_id"], i["evidence"]) for i in movie] == [(2, "digital")]
    assert db.execute(
        text("""
        SELECT digital_on = CURRENT_DATE - 2 AND physical_on = CURRENT_DATE + 30
        FROM catalog_movie_availability WHERE tmdb_id = 2
    """)
    ).scalar_one()

    url = "/api/suggestions?media_type=tv&group=series&page_size=1"
    response = client.get(url)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == 1
    assert [(i["tmdb_id"], i["season_number"], i["reason"]) for i in result["items"]] == [
        (1, 2, "recent"),
        (1, 1, "missing"),
    ]
    works = [{"media_type": "tv", "tmdb_id": 1, "season_number": n} for n in (1, 2)]
    assert client.post("/api/suggestions/hide", json=works).status_code == 204
    assert client.get(url).json()["total"] == 0
    assert all(h["variant_key"] is None for h in client.get("/api/suggestions/hidden").json())
    make_user(db, "other")
    assert client.post("/api/auth/logout").status_code == 204
    login(client, "other")
    assert client.get(url).json()["total"] == 1
    assert client.post("/api/auth/logout").status_code == 204
    login(client, "member")
    assert client.post("/api/suggestions/unhide", json=works).status_code == 204
    assert client.get(url).json()["total"] == 1

    optional = ("movie_release_dates", "series_last_episode_to_air", "series_next_episode_to_air")
    for table in optional:
        source.execute(f"ALTER TABLE {table} RENAME TO {table}_hidden")
    source.commit()
    try:
        db.rollback()
        refresh_catalog()
        movies = client.get("/api/suggestions?media_type=movie").json()
        assert movies["readiness_available"] is False
        assert movies["items"] == []
        tv = client.get(url).json()
        assert tv["readiness_available"] is True
        assert [(i["tmdb_id"], i["season_number"]) for i in tv["items"]] == [(1, 1)]
    finally:
        for table in optional:
            source.execute(f"ALTER TABLE {table}_hidden RENAME TO {table}")
        source.commit()


def test_hidden_suggestion_quota_is_atomic_and_allows_replays(client, db, monkeypatch):
    monkeypatch.setattr(suggestions, "MAX_HIDDEN_PER_MEMBER", 1)
    make_user(db, "member")
    login(client, "member")
    first = {"media_type": "movie", "tmdb_id": 1}
    second = {"media_type": "movie", "tmdb_id": 2}
    url = "/api/suggestions/hide"
    assert client.post(url, json=[first, second]).status_code == 409
    assert client.get("/api/suggestions/hidden").json() == []
    assert client.post(url, json=first).status_code == 204
    assert client.post(url, json=first).status_code == 204
    assert client.post(url, json=second).status_code == 409
    assert client.post("/api/suggestions/unhide", json=first).status_code == 204
    assert client.post(url, json=second).status_code == 204
