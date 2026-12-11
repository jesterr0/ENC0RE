"""Source modes and the members' releases list (docs/scope/observe-only-sources.md)."""

from __future__ import annotations

import threading
from datetime import timedelta

import psycopg
import pytest
from sqlalchemy import create_engine, select

from enc0re.ingest import hash_token
from enc0re.matching.apply import process_sighting
from enc0re.migrate import upgrade
from enc0re.models import (
    CatalogSeason,
    CatalogTitle,
    Claim,
    ClaimEvent,
    OutboxEvent,
    Release,
    ReleaseSource,
    Sighting,
)
from enc0re.settings import set_setting
from tests.conftest import ADMIN_URL, db_url, login, make_user, recreate_database
from tests.test_api_tokens import bearer, new_token
from tests.test_completion import PACK, T0, claim_id, count, sighting  # noqa: F401

# ---------------------------------------------------------------- helpers


def add_source(db, name: str, mode: str = "trusted") -> ReleaseSource:
    s = ReleaseSource(name=name, label=name.title(), mode=mode, token_hash=hash_token(name))
    db.add(s)
    db.commit()
    return s


def match(db, sid: int):
    d = process_sighting(db, sid)
    db.commit()
    db.expire_all()
    return d


# ---------------------------------------------------------------- migration


def test_migration_maps_the_trusted_flag():
    name = "enc0re_test_source_modes"
    recreate_database(name)
    url = db_url(name)
    try:
        upgrade(url, "0004")
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO release_source (name, label, trusted, token_hash) VALUES"
                " ('a', 'A', true, 'h1'), ('b', 'B', false, 'h2')"
            )
        engine.dispose()
        upgrade(url)
        engine = create_engine(url)
        with engine.connect() as conn:
            rows = conn.exec_driver_sql("SELECT name, mode FROM release_source ORDER BY name").all()
        engine.dispose()
        assert [tuple(r) for r in rows] == [("a", "trusted"), ("b", "review")]
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


# ---------------------------------------------------------------- observe


def test_observe_records_the_release_but_never_completes(db, claim_id):  # noqa: F811
    sid = sighting(db, add_source(db, "archive", "observe"))
    d = match(db, sid)
    assert (d.status, d.reason) == ("matched", "observed_only")
    assert db.get(Claim, claim_id).state == "active"
    s = db.get(Sighting, sid)
    assert s.release_id is not None and s.claim_id == claim_id
    assert count(db, OutboxEvent) == 0
    assert count(db, ClaimEvent, ClaimEvent.kind == "completed") == 0

    # A trusted source seeing the same release later completes the claim as usual.
    tid = sighting(db, add_source(db, "tracker"), item="9", hours=30)
    assert match(db, tid).reason == "completed"
    claim = db.get(Claim, claim_id)
    assert claim.state == "completed" and claim.completed_sighting_id == tid
    assert count(db, Release) == 1


def test_observe_never_asks_for_review(db, client, claim_id):  # noqa: F811
    set_setting(db, "matching.group_tags", [])
    db.commit()
    src = add_source(db, "archive", "observe")
    sid = sighting(db, src)
    d = match(db, sid)
    assert (d.status, d.reason) == ("ignored", "group_tags_unset")
    assert count(db, Release) == 0

    make_user(db, "boss", role="manager")
    login(client, "boss")
    page = client.get("/api/sightings").json()
    assert page["unresolved"] == 0 and page["items"] == []
    # Kept with its reason, on the source's own list.
    ignored = client.get(f"/api/sightings?status=ignored&source_id={src.id}").json()
    (item,) = ignored["items"]
    assert (item["reason"], item["source_mode"]) == ("group_tags_unset", "observe")
    (listed,) = client.get("/api/sources").json()
    assert (listed["mode"], listed["trusted"], listed["ignored"]) == ("observe", False, 1)


@pytest.mark.parametrize("same_release", [True, False])
def test_observe_racing_a_trusted_sighting(db, claim_id, same_release):  # noqa: F811
    """Only the trusted sighting completes, whichever runs first."""
    from enc0re.db import get_sessionmaker

    observe = [
        sighting(
            db,
            add_source(db, f"obs{i}", "observe"),
            name=PACK if same_release else f"Show.S01.2160p.WEB-DL.REPACK{i}-GRP",
            item=str(i),
        )
        for i in range(4)
    ]
    trusted = sighting(db, add_source(db, "tracker"), item="t")
    ids = [*observe, trusted]
    barrier = threading.Barrier(len(ids))
    reasons: dict[int, str] = {}
    errors: list[Exception] = []

    def work(sid):
        session = get_sessionmaker()()
        try:
            barrier.wait()
            d = process_sighting(session, sid)
            session.commit()
            reasons[sid] = d.reason
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
        finally:
            session.close()

    threads = [threading.Thread(target=work, args=(i,)) for i in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert reasons[trusted] == "completed"
    assert {reasons[i] for i in observe} <= {"observed_only", "no_active_claim"}
    db.expire_all()
    claim = db.get(Claim, claim_id)
    assert claim.state == "completed" and claim.completed_sighting_id == trusted
    assert count(db, OutboxEvent) == 1
    assert count(db, Sighting, Sighting.match_reason == "completed") == 1


def test_leaving_review_mode_matches_waiting_sightings(db, client, claim_id):  # noqa: F811
    src = add_source(db, "mirror", "review")
    sid = sighting(db, src)
    assert match(db, sid).reason == "untrusted_source"
    make_user(db, "boss", role="admin")
    login(client, "boss")
    r = client.patch(f"/api/sources/{src.id}", json={"mode": "observe"})
    assert r.status_code == 200 and r.json()["mode"] == "observe"
    db.expire_all()
    assert db.get(Sighting, sid).match_status == "pending"
    assert match(db, sid).reason == "observed_only"
    assert db.get(Claim, claim_id).state == "active"

    # Back to review: settled sightings keep their outcome.
    assert client.patch(f"/api/sources/{src.id}", json={"mode": "review"}).status_code == 200
    db.expire_all()
    assert db.get(Sighting, sid).match_reason == "observed_only"
    assert client.patch(f"/api/sources/{src.id}", json={"mode": "nope"}).status_code == 422


def test_create_source_with_a_mode(db, client):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    r = client.post("/api/sources", json={"name": "archive", "label": "Archive", "mode": "observe"})
    assert r.status_code == 201 and r.json()["mode"] == "observe"
    r = client.post("/api/sources", json={"name": "mirror", "label": "Mirror"})
    assert r.json()["mode"] == "review"  # the safe default
    token = r.json()["token"]
    who = client.get("/api/ingest/v1/source", headers=bearer(token)).json()
    assert (who["mode"], who["trusted"]) == ("review", False)


def test_disabled_trusted_source_does_not_complete(db, claim_id):  # noqa: F811
    src = add_source(db, "tracker")
    src.enabled = False
    db.commit()
    sid = sighting(db, src)
    assert match(db, sid).reason == "untrusted_source"


# ---------------------------------------------------------------- the list


@pytest.fixture
def releases(db, claim_id):  # noqa: F811
    """Three releases: one seen on tracker and archive, one only on archive, a movie on tracker."""
    db.add_all(
        [
            CatalogSeason(series_id=1399, season_number=2),
            CatalogTitle(media_type="movie", tmdb_id=603, title="The Matrix", poster_path="/m.jpg"),
        ]
    )
    db.commit()
    tracker = add_source(db, "tracker")
    archive = add_source(db, "archive", "observe")
    mirror = add_source(db, "mirror", "review")
    both = "Show.S01.2160p.WEB-DL.DV-GRP"
    only_archive = "Show.S02.2160p.WEB-DL-GRP"
    for sid in (
        sighting(db, tracker, name=both, item="1", hours=24),
        sighting(db, archive, name=both.replace(".", " "), item="a1", hours=25),
        sighting(db, archive, name=only_archive, item="a2", hours=48),
        # Waits for confirmation: not a release, not "seen on" the mirror.
        sighting(db, mirror, name=only_archive, item="m1", hours=49),
    ):
        match(db, sid)
    movie = Sighting(
        source_id=tracker.id,
        source_item_id="2",
        raw_name="The.Matrix.1999.2160p.UHD.BluRay-GRP",
        published_at=T0 + timedelta(hours=72),
        external_ids={"tmdb": {"media_type": "movie", "id": 603}},
        url="https://tracker.example/t/2",
    )
    db.add(movie)
    db.commit()
    match(db, movie.id)
    assert count(db, Release) == 3
    return {"tracker": tracker, "archive": archive, "mirror": mirror}


def names(page) -> list[str]:
    return [r["name"] for r in page["items"]]


def test_members_see_releases_with_their_sources(db, client, releases):
    make_user(db, "bob")
    login(client, "bob")
    page = client.get("/api/releases").json()
    assert page["total"] == 3
    # Newest first.
    assert names(page) == [
        "The.Matrix.1999.2160p.UHD.BluRay-GRP",
        "Show.S02.2160p.WEB-DL-GRP",
        "Show.S01.2160p.WEB-DL.DV-GRP",
    ]
    movie, s2, s1 = page["items"]
    assert (movie["title"], movie["poster_path"], movie["season_number"]) == (
        "The Matrix",
        "/m.jpg",
        None,
    )
    assert (s1["title"], s1["season_number"], s1["variant_label"]) == ("Show", 1, "2160p")
    # One release, two sources: the badges merge sightings.
    assert [(x["source"], x["url"]) for x in s1["seen_on"]] == [
        ("tracker", "https://tracker.example/t/1"),
        ("archive", "https://archive.example/t/a1"),
    ]
    assert [x["source"] for x in s2["seen_on"]] == ["archive"]
    assert {s["name"] for s in page["sources"]} == {"tracker", "archive", "mirror"}
    assert [v["key"] for v in page["variants"]] == ["res=1080p", "res=2160p"]


def test_release_filters(db, client, releases):
    make_user(db, "bob")
    login(client, "bob")

    def get(**params):
        return client.get("/api/releases", params=params).json()

    assert names(get(seen_on="tracker")) == [
        "The.Matrix.1999.2160p.UHD.BluRay-GRP",
        "Show.S01.2160p.WEB-DL.DV-GRP",
    ]
    # On the archive but not on the tracker yet.
    page = get(seen_on="archive", not_seen_on="tracker")
    assert (page["total"], names(page)) == (1, ["Show.S02.2160p.WEB-DL-GRP"])
    # The mirror's sighting waits for confirmation, so nothing is seen on it.
    assert get(seen_on="mirror")["total"] == 0
    assert get(not_seen_on="mirror")["total"] == 3
    assert get(seen_on="nope")["total"] == 0
    assert names(get(media_type="movie")) == ["The.Matrix.1999.2160p.UHD.BluRay-GRP"]
    assert get(variant_key="res=1080p")["total"] == 0
    assert get(q="matrix")["total"] == 1  # title
    assert get(q="dv-grp")["total"] == 1  # release name
    assert get(q="100%_")["total"] == 0  # LIKE characters are literal
    # Pagination keeps the filtered total.
    first = get(not_seen_on="archive", page_size=1)
    assert (first["total"], len(first["items"])) == (1, 1)
    second = get(page=2, page_size=2)
    assert (second["total"], names(second)) == (3, ["Show.S01.2160p.WEB-DL.DV-GRP"])


def test_dismissed_sighting_is_not_a_badge(db, client, releases):
    make_user(db, "boss", role="manager")
    login(client, "boss")
    sid = db.scalar(select(Sighting.id).where(Sighting.source_item_id == "a1"))
    assert client.post(f"/api/sightings/{sid}/dismiss", json={}).status_code == 200
    page = client.get("/api/releases", params={"seen_on": "archive"}).json()
    assert names(page) == ["Show.S02.2160p.WEB-DL-GRP"]


def test_releases_need_a_login(client, anon):
    assert anon.get("/api/releases").status_code == 401


@pytest.fixture
def anon(client):
    from fastapi.testclient import TestClient

    with TestClient(client.app) as c:
        yield c


# ---------------------------------------------------------------- read API 1.1


def test_read_api_releases(db, client, anon, releases):
    make_user(db, "bob")
    login(client, "bob")
    token = new_token(client)["token"]
    r = anon.get("/api/v1/releases", headers=bearer(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"total", "page", "page_size", "items"}
    assert (body["total"], body["page"], body["page_size"]) == (3, 1, 50)
    item = body["items"][-1]
    assert set(item) == {
        "id",
        "media_type",
        "tmdb_id",
        "season_number",
        "variant_key",
        "variant_label",
        "title",
        "poster_path",
        "name",
        "group_tag",
        "published_at",
        "first_seen_at",
        "seen_on",
    }
    assert set(item["seen_on"][0]) == {"source", "source_label", "url", "published_at"}
    page = anon.get(
        "/api/v1/releases",
        params={"seen_on": "archive", "not_seen_on": "tracker"},
        headers=bearer(token),
    ).json()
    assert [i["name"] for i in page["items"]] == ["Show.S02.2160p.WEB-DL-GRP"]
    assert anon.get("/api/v1/releases").status_code == 401
    assert (
        anon.get("/api/v1/releases", params={"page_size": 101}, headers=bearer(token)).status_code
        == 422
    )
    # The browser's cookie isn't enough.
    assert client.get("/api/v1/releases").status_code == 401


def test_search_lists_a_titles_releases_and_where_each_was_seen(db, client, releases):
    set_setting(db, "claims.scopes", ["movie", "season"])
    db.commit()
    make_user(db, "bob")
    login(client, "bob")
    # Without the flag a hit carries no releases.
    plain = client.get("/api/search", params={"q": "tmdb:603"}).json()
    assert plain[0]["releases"] == 1 and plain[0]["release_list"] == []
    hit = client.get("/api/search", params={"q": "tmdb:603", "with_releases": "true"}).json()[0]
    [release] = hit["release_list"]
    assert release["name"] == "The.Matrix.1999.2160p.UHD.BluRay-GRP"
    assert [s["source"] for s in release["seen_on"]] == ["tracker"]
    assert release["seen_on"][0]["url"] == "https://tracker.example/t/2"
