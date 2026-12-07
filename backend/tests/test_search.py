"""Title search (enc0re.catalog.search)."""

import pytest
from sqlalchemy import text

from enc0re.catalog.search import parse, search_titles
from enc0re.models import CatalogTitle
from enc0re.settings import set_setting
from tests.conftest import login, make_user

TITLES = [
    # media_type, tmdb_id, title, original_title, release_date, popularity, imdb_id
    ("tv", 1420, "New Girl", "New Girl", "2011-09-20", 1500.0, "tt1826940"),
    ("movie", 9001, "New Girl", "New Girl", "1969-04-07", 0.4, None),
    ("movie", 9002, "New Girls 24 Hours", None, "2015-09-01", 0.3, None),
    ("movie", 557, "Spider-Man", "Spider-Man", "2002-05-01", 30.0, "tt0145487"),
    ("movie", 634649, "Spider-Man: No Way Home", None, "2021-12-15", 47.0, None),
    ("movie", 194, "Amélie", "Le Fabuleux Destin d'Amélie Poulain", "2001-04-25", 18.0, None),
    ("movie", 13804, "Fast & Furious", None, "2009-04-02", 1.1, None),
    ("movie", 346364, "It", "It", "2017-09-06", 14.6, None),
    ("movie", 9100, "Itchy Feet", None, "1990-01-01", 90.0, None),
    ("tv", 1429, "Attack on Titan", "進撃の巨人", "2013-04-07", 120.0, None),
    ("movie", 438631, "Dune", "Dune", "2021-09-15", 60.0, None),
    ("movie", 841, "Dune", "Dune", "1984-12-14", 20.0, None),
    ("movie", 693134, "Dune: Part Two", None, "2024-02-27", 80.0, None),
    ("tv", 9200, "The Wire", None, "2002-06-02", 1400.0, None),
    ("movie", 9201, "The", None, "2021-01-16", 0.2, None),
    ("movie", 9300, "Overlord", None, "2018-11-01", 51.0, None),
    ("tv", 9301, "Lord of Mysteries", None, "2025-06-28", 17.0, None),
]


@pytest.fixture
def catalog(db):
    for mt, tid, title, orig, released, pop, imdb in TITLES:
        db.add(
            CatalogTitle(
                media_type=mt,
                tmdb_id=tid,
                title=title,
                original_title=orig,
                release_date=released,
                popularity=pop,
                imdb_id=imdb,
            )
        )
    db.execute(
        text(
            "INSERT INTO catalog_season (series_id, season_number, name)"
            " VALUES (1420, 0, 'Specials'), (1420, 1, 'S1'), (1420, 2, 'S2')"
        )
    )
    db.commit()


def titles(db, q, media_types=("movie", "tv"), limit=10):
    return [(h.title, h.release_date.year) for h in search_titles(db, q, list(media_types), limit)]


def test_fold_ignores_case_accents_punctuation_and_spaces(db, catalog):
    for q in ("spider man", "SPIDERMAN", "spider-man", "Spider–Man"):
        # The exact title first, though No Way Home is more popular.
        assert titles(db, q)[:2] == [("Spider-Man", 2002), ("Spider-Man: No Way Home", 2021)], q
    assert titles(db, "amelie")[0] == ("Amélie", 2001)
    assert titles(db, "fast and furious")[0] == ("Fast & Furious", 2009)


def test_original_title_and_non_latin_scripts_match(db, catalog):
    assert titles(db, "fabuleux destin")[0] == ("Amélie", 2001)
    assert titles(db, "進撃の巨人")[0] == ("Attack on Titan", 2013)


def test_popular_titles_outrank_obscure_exact_matches(db, catalog):
    # An obscure film called "The" does not push The Wire down.
    assert titles(db, "the")[0] == ("The Wire", 2002)
    # An exact match still beats a more popular title that only contains the text.
    assert titles(db, "new girl")[:2] == [("New Girl", 2011), ("New Girl", 1969)]


def test_word_start_beats_inside_a_word(db, catalog):
    found = titles(db, "lord")
    assert found.index(("Lord of Mysteries", 2025)) < found.index(("Overlord", 2018))


def test_short_text_matches_whole_titles_only(db, catalog):
    assert titles(db, "it") == [("It", 2017)]  # not Itchy Feet
    assert titles(db, "ne") == []


def test_trailing_year_narrows(db, catalog):
    assert titles(db, "new girl 2011") == [("New Girl", 2011)]
    assert titles(db, "Dune (1984)") == [("Dune", 1984)]
    # Other years drop out: Dune: Part Two does not match "dune1984".
    assert parse("Dune (1984)").base == "Dune"


def test_title_with_a_year_in_its_name_is_still_found(db):
    db.add(
        CatalogTitle(
            media_type="movie",
            tmdb_id=78,
            title="Blade Runner 2049",
            release_date="2017-10-04",
            popularity=5.0,
        )
    )
    db.commit()
    assert titles(db, "blade runner 2049") == [("Blade Runner 2049", 2017)]


def test_links_and_ids_look_up_directly(db, catalog):
    for q in (
        "https://www.themoviedb.org/tv/1420-new-girl",
        "tv/1420",
        "tmdb:1420",
        "https://www.imdb.com/title/tt1826940/",
        "tt1826940",
    ):
        assert titles(db, q) == [("New Girl", 2011)], q


def test_media_types_limit_and_blank_input(db, catalog):
    assert all(h.media_type == "tv" for h in search_titles(db, "new girl", ["tv"], 10))
    assert len(search_titles(db, "dune", ["movie", "tv"], 2)) == 2
    assert search_titles(db, "   ", ["movie", "tv"], 10) == []
    assert search_titles(db, "!!!", ["movie", "tv"], 10) == []


def test_search_api_reports_state_and_respects_scopes(client, db, catalog):
    make_user(db, "ann")
    login(client, "ann")
    r = client.get("/api/search", params={"q": "new girl", "limit": 5})
    assert r.status_code == 200, r.text
    first = r.json()[0]
    assert first["tmdb_id"] == 1420 and first["media_type"] == "tv"
    assert first["season_count"] == 2  # specials not counted
    assert first["active_claims"] == 0 and first["releases"] == 0 and first["blocked"] is False

    set_setting(db, "claims.scopes", ["season"])
    db.commit()
    r = client.get("/api/search", params={"q": "new girl"})
    assert {h["media_type"] for h in r.json()} == {"tv"}

    assert client.get("/api/search", params={"q": "x", "limit": 51}).status_code == 422


def test_search_needs_a_session(client):
    assert client.get("/api/search", params={"q": "dune"}).status_code == 401
