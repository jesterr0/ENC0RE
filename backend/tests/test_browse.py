"""Milestone 1 exit check: multi-page availability queries return correct results
for movies and seasons.

A deterministic random dataset (overlapping movie/series ids, popularity ties
and NULLs, specials, mixed claim/release states) is paged through with the real
query and compared against a brute-force Python reference.
"""

import itertools
import random
from datetime import date

import pytest
from sqlalchemy import text

from enc0re.catalog.browse import BrowseQuery, browse
from enc0re.models import (
    CatalogSeason,
    CatalogTitle,
    CatalogTitleGenre,
    Claim,
    HiddenSuggestion,
    Release,
)
from tests.conftest import login, make_user

VARIANTS = ("res=1080p", "res=2160p")


@pytest.fixture
def dataset(db):
    rng = random.Random(20261201)
    alice = make_user(db, "alice")
    bob = make_user(db, "bob")
    members = {alice.id: "alice", bob.id: "bob"}

    titles, genres, seasons = [], [], []
    for media_type, count, genre_ids in (("movie", 120, (18, 35)), ("tv", 40, (18, 10765))):
        for tmdb_id in range(1, count + 1):
            pop = rng.choice([None, 1.0, 1.0, 2.5, 7.0, 7.0, rng.uniform(0, 100)])
            year = rng.choice([None, *range(1990, 2021)])
            titles.append(
                CatalogTitle(
                    media_type=media_type,
                    tmdb_id=tmdb_id,
                    title=f"{media_type} {tmdb_id}",
                    release_date=date(year, 6, 1) if year else None,
                    popularity=pop,
                )
            )
            for g in genre_ids:
                if rng.random() < 0.5:
                    genres.append(
                        CatalogTitleGenre(media_type=media_type, genre_id=g, tmdb_id=tmdb_id)
                    )
            if media_type == "tv":
                first = 0 if rng.random() < 0.3 else 1
                for n in range(first, rng.randint(1, 5) + 1):
                    aired = rng.choice([None, *range(1990, 2021)])
                    seasons.append(
                        CatalogSeason(
                            series_id=tmdb_id,
                            season_number=n,
                            name=f"S{n}",
                            air_date=date(aired, 3, 1) if aired else None,
                        )
                    )
    db.add_all(titles + genres + seasons)
    db.flush()

    units = [("movie", t.tmdb_id, None) for t in titles if t.media_type == "movie"]
    units += [("tv", s.series_id, s.season_number) for s in seasons]
    # Seasons TMDB doesn't list (decision 0002): past the last listed one, or
    # specials on a series without them. They show once they have a claim of
    # any state or a release.
    listed = {(s.series_id, s.season_number) for s in seasons}
    unlisted = set()
    for tid in range(1, 41):
        if rng.random() < 0.35:
            last = max(n for (t, n) in listed if t == tid)
            sn = rng.choice([last + rng.randint(1, 3), 0])
            if (tid, sn) not in listed:
                unlisted.add((tid, sn))
    units += [("tv", tid, sn) for tid, sn in sorted(unlisted)]
    released, active, hidden = set(), {}, set()
    for mt, tid, sn in units:
        touched = False
        for v in VARIANTS:
            if rng.random() < 0.15:
                # Hidden by alice; independent of state, so some hidden units are open.
                hidden.add((alice.id, mt, tid, sn, v))
                db.add(
                    HiddenSuggestion(
                        user_id=alice.id,
                        media_type=mt,
                        tmdb_id=tid,
                        season_number=sn,
                        variant_key=v,
                    )
                )
            roll = rng.random()
            if (tid, sn) in unlisted and v == VARIANTS[-1] and not touched:
                roll = rng.random() * 0.5  # make sure the unit shows
            key = (mt, tid, sn, v)
            touched = touched or roll < 0.5
            if roll < 0.2:
                released.add(key)
                db.add(
                    Release(
                        media_type=mt,
                        tmdb_id=tid,
                        season_number=sn,
                        variant_key=v,
                        title_snapshot="x",
                    )
                )
            elif roll < 0.35:
                member = rng.choice(list(members))
                active[key] = members[member]
                db.add(
                    Claim(
                        member_id=member,
                        media_type=mt,
                        tmdb_id=tid,
                        season_number=sn,
                        variant_key=v,
                        title_snapshot="x",
                        state="active",
                    )
                )
            elif roll < 0.5:
                # Closed claims must not affect availability.
                db.add(
                    Claim(
                        member_id=alice.id,
                        media_type=mt,
                        tmdb_id=tid,
                        season_number=sn,
                        variant_key=v,
                        title_snapshot="x",
                        state=rng.choice(["completed", "canceled", "expired"]),
                    )
                )
    db.commit()
    return {
        "titles": titles,
        "genres": {(g.media_type, g.tmdb_id, g.genre_id) for g in genres},
        "seasons": seasons,
        "unlisted": unlisted,
        "released": released,
        "active": active,
        "hidden": hidden,
        "alice": alice.id,
    }


def reference(data, q: BrowseQuery) -> list[tuple]:
    """Brute-force expected result: list of (tmdb_id, season_number, state, claimed_by)."""
    titles = {t.tmdb_id: t for t in data["titles"] if t.media_type == q.media_type}
    if q.media_type == "movie":
        units = [(tid, None, None) for tid in titles]
    else:
        units = [
            (s.series_id, s.season_number, s.air_date)
            for s in data["seasons"]
            if s.season_number > 0 or (q.include_specials and s.season_number == 0)
        ] + [
            (tid, sn, None)
            for tid, sn in data["unlisted"]
            if sn > 0 or (q.include_specials and sn == 0)
        ]
    out = []
    for tid, sn, aired in units:
        t = titles[tid]
        if q.genre_id is not None and (q.media_type, tid, q.genre_id) not in data["genres"]:
            continue
        shown = aired or t.release_date  # a season's own air date wins
        year = shown.year if shown else None
        if q.year_from is not None and (year is None or year < q.year_from):
            continue
        if q.year_to is not None and (year is None or year > q.year_to):
            continue
        key = (q.media_type, tid, sn, q.variant_key)
        if (
            q.has_variant is not None
            and (q.media_type, tid, sn, q.has_variant) not in data["released"]
        ):
            continue
        if q.hidden_for is not None and (q.hidden_for, *key) in data["hidden"]:
            continue
        released = key in data["released"]
        claimed_by = data["active"].get(key)
        if q.availability == "needs" and (released or claimed_by):
            continue
        state = "released" if released else ("claimed" if claimed_by else "open")
        out.append((t.popularity, tid, sn, state, claimed_by))
    out.sort(key=lambda r: (r[0] is None, -(r[0] or 0), r[1], r[2] if r[2] is not None else -1))
    return [r[1:] for r in out]


def page_through(db, q: BrowseQuery) -> tuple[list[tuple], set[int | None]]:
    """Follow has_more to the last page. Only the last page knows the total."""
    rows, totals, page = [], set(), 1
    while True:
        res = browse(db, BrowseQuery(**{**q.__dict__, "page": page}))
        rows += [(i.tmdb_id, i.season_number, i.state, i.claimed_by) for i in res.items]
        if res.has_more:
            assert res.total is None and len(res.items) == q.page_size
        else:
            totals.add(res.total)
            return rows, totals
        page += 1


CASES = list(
    itertools.product(
        ("movie", "tv"),
        VARIANTS,
        ("needs", "all"),
        (None, 18),
        (None, (2000, 2010)),
        (False, True),
    )
)


@pytest.mark.parametrize("media_type,variant,availability,genre,years,specials", CASES)
def test_paging_matches_reference(
    db, dataset, media_type, variant, availability, genre, years, specials
):
    if media_type == "movie" and specials:
        pytest.skip("specials apply to seasons only")
    q = BrowseQuery(
        media_type=media_type,
        variant_key=variant,
        availability=availability,
        genre_id=genre,
        year_from=years[0] if years else None,
        year_to=years[1] if years else None,
        include_specials=specials,
        page_size=7,
    )
    expected = reference(dataset, q)
    got, totals = page_through(db, q)
    assert totals == {len(expected)}
    assert got == expected
    assert len(set(got)) == len(got), "a unit appeared on two pages"


def page_through_series(db, q: BrowseQuery) -> tuple[list[tuple], set[int], list[int]]:
    """Like page_through, for group_series: pages hold page_size series."""
    rows, totals, sizes, page = [], set(), [], 1
    while True:
        res = browse(db, BrowseQuery(**{**q.__dict__, "page": page}))
        series = {i.tmdb_id for i in res.items}
        sizes.append(len(series))
        rows += [(i.tmdb_id, i.season_number, i.state, i.claimed_by) for i in res.items]
        if res.has_more:
            assert res.total is None
        else:
            totals.add(res.total)
            return rows, totals, sizes
        page += 1


SERIES_CASES = list(
    itertools.product(VARIANTS, ("needs", "all"), (None, 18), (None, (2000, 2010)), (False, True))
)


@pytest.mark.parametrize("variant,availability,genre,years,specials", SERIES_CASES)
def test_series_paging_matches_reference(
    db, dataset, variant, availability, genre, years, specials
):
    q = BrowseQuery(
        media_type="tv",
        variant_key=variant,
        availability=availability,
        genre_id=genre,
        year_from=years[0] if years else None,
        year_to=years[1] if years else None,
        include_specials=specials,
        group_series=True,
        page_size=3,
    )
    # Same units in the same order as per-season paging; only the page cut moves.
    expected = reference(dataset, q)
    got, totals, sizes = page_through_series(db, q)
    series = list(dict.fromkeys(tid for tid, *_ in expected))
    assert totals == {len(series)}
    assert got == expected
    assert all(n == 3 for n in sizes[:-1]), "a page held fewer series than page_size"


@pytest.mark.parametrize("group_series", (False, True))
def test_page_past_the_end_knows_no_total(db, dataset, group_series):
    q = BrowseQuery(
        media_type="tv",
        variant_key=VARIANTS[0],
        availability="all",
        group_series=group_series,
        page=10_000,
        page_size=3,
    )
    res = browse(db, q)
    assert (res.items, res.has_more, res.total) == ([], False, None)


def test_series_paging_keeps_all_seasons_together(db, dataset):
    q = BrowseQuery(media_type="tv", variant_key=VARIANTS[0], availability="all", group_series=True)
    first = browse(db, BrowseQuery(**{**q.__dict__, "page_size": 4}))
    seasons = {}
    for i in first.items:
        seasons.setdefault(i.tmdb_id, []).append(i.season_number)
    assert len(seasons) == 4
    assert any(len(v) > 1 for v in seasons.values()), "dataset has no multi-season series"
    # Every season of those series that matches is on this page, none on the next.
    nxt = browse(db, BrowseQuery(**{**q.__dict__, "page_size": 4, "page": 2}))
    assert not seasons.keys() & {i.tmdb_id for i in nxt.items}


SUGGESTION_CASES = list(
    itertools.product(("movie", "tv"), VARIANTS, (False, True), (False, True), (None, 18))
)


@pytest.mark.parametrize("media_type,variant,has_other,hide,genre", SUGGESTION_CASES)
def test_suggestion_filters_match_reference(
    db, dataset, media_type, variant, has_other, hide, genre
):
    other = next(v for v in VARIANTS if v != variant)
    q = BrowseQuery(
        media_type=media_type,
        variant_key=variant,
        availability="needs",
        genre_id=genre,
        has_variant=other if has_other else None,
        hidden_for=dataset["alice"] if hide else None,
        page_size=5,
    )
    expected = reference(dataset, q)
    got, totals = page_through(db, q)
    assert totals == {len(expected)}
    assert got == expected
    if has_other or hide:
        unfiltered = reference(
            dataset, BrowseQuery(**{**q.__dict__, "has_variant": None, "hidden_for": None})
        )
        assert len(expected) < len(unfiltered), "filter had no effect on this dataset"


def test_dataset_exercises_the_hard_cases(dataset):
    """Guard against the random dataset silently losing coverage."""
    pops = [t.popularity for t in dataset["titles"]]
    assert None in pops and pops.count(7.0) > 2
    assert any(s.season_number == 0 for s in dataset["seasons"])
    unlisted = dataset["unlisted"]
    assert any(sn > 0 for _, sn in unlisted) and any(sn == 0 for _, sn in unlisted)
    # Unlisted seasons in every state, including one with only a closed claim.
    tv_units = {(tid, sn) for (mt, tid, sn, _) in dataset["released"] if mt == "tv"}
    claimed = {(tid, sn) for (mt, tid, sn, _) in dataset["active"] if mt == "tv"}
    assert unlisted & tv_units and unlisted & claimed and unlisted - tv_units - claimed
    assert {k[0] for k in dataset["released"]} == {"movie", "tv"}
    assert {k[0] for k in dataset["active"]} == {"movie", "tv"}
    movie_ids = {t.tmdb_id for t in dataset["titles"] if t.media_type == "movie"}
    tv_ids = {t.tmdb_id for t in dataset["titles"] if t.media_type == "tv"}
    assert movie_ids & tv_ids


def test_one_active_claim_per_unit_is_enforced(db, dataset):
    (mt, tid, sn, v), _ = next(iter(dataset["active"].items()))
    member = db.execute(text("SELECT id FROM app_user LIMIT 1")).scalar_one()
    db.add(
        Claim(
            member_id=member,
            media_type=mt,
            tmdb_id=tid,
            season_number=sn,
            variant_key=v,
            title_snapshot="x",
            state="active",
        )
    )
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        db.commit()


def test_browse_api(client, db, dataset):
    assert (
        client.get("/api/browse", params={"media_type": "tv", "variant": "res=1080p"}).status_code
        == 401
    )
    login(client, "alice")

    r = client.get("/api/browse", params={"media_type": "tv", "variant": "res=9999p"})
    assert r.status_code == 422

    r = client.get(
        "/api/browse",
        params={
            "media_type": "tv",
            "variant": "res=1080p",
            "availability": "all",
            "page_size": 100,
        },
    )
    assert r.status_code == 200
    body = r.json()
    q = BrowseQuery(media_type="tv", variant_key="res=1080p", availability="all", page_size=100)
    expected = reference(dataset, q)
    assert len(expected) > 100, "the dataset should fill more than one page"
    assert body["has_more"] is True and body["total"] is None
    assert [
        (i["tmdb_id"], i["season_number"], i["state"], i["claimed_by"]) for i in body["items"]
    ] == expected[:100]

    variants = client.get("/api/variants").json()
    assert [v["key"] for v in variants] == list(VARIANTS)
