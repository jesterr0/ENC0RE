"""One release seen on several trackers is one release, however each spells it.

Every test posts sightings through the ingest API, runs the matching task and
reads back the releases, so it holds for any implementation."""

import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

import conftest
from conftest import db_url, eventually, login, make_user, run_task, set_setting

MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
RANGES = [
    {"key": "sdr", "label": "SDR"},
    {"key": "hdr", "label": "HDR10"},
    {"key": "hdr10plus", "label": "HDR10+", "carries": ["hdr"]},
    {"key": "dv", "label": "Dolby Vision", "carries": ["hdr"]},
    {"key": "dv-hdr10plus", "label": "Dolby Vision HDR10+", "carries": ["dv", "hdr10plus"]},
]
PROFILE = {
    "attributes": [
        {"key": "res", "label": "Resolution",
         "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}]},
        {"key": "dr", "label": "Dynamic Range", "default": "sdr", "values": RANGES},
    ],
    "variants": [{"res": "1080p", "dr": "sdr"}] + [{"res": "2160p", "dr": r["key"]} for r in RANGES],
}
WITH_CUTS = {**PROFILE, "qualifiers": [{"key": "cut", "label": "Cut", "values": [
    {"key": "extended", "label": "Extended"}, {"key": "uncut", "label": "Uncut"}]}]}
SDR, DV, HDR = "dr=sdr|res=1080p", "dr=dv|res=2160p", "dr=hdr|res=2160p"
HDR10PLUS, DV_HDR10PLUS = "dr=hdr10plus|res=2160p", "dr=dv-hdr10plus|res=2160p"


class World:
    def __init__(self, db, client):
        self.db, self.client = db, client
        self.member = make_user(db, "ann")

    def profile(self, definition):
        self.db.execute("INSERT INTO variant_profile (version, definition)"
                        " SELECT max(version) + 1, %s::jsonb FROM variant_profile", (json.dumps(definition),))

    def claim(self, variant):
        return self.db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, variant_key, title_snapshot, created_at)"
            " VALUES (%s, 'movie', 603, %s, 'x', '2026-11-01T00:00:00Z') RETURNING id", (self.member, variant)).fetchone()[0]

    def post(self, source, *names, ids=MOVIE, evidence=None, first=1, run=True):
        body = {"contract": "1.0", "sightings": [
            {"source_item_id": str(first + i), "raw_name": name, "published_at": "2026-11-20T12:00:00Z",
             "external_ids": ids, "evidence": evidence or {}} for i, name in enumerate(names)]}
        r = self.client.post("/api/ingest/v1/sightings", headers={"Authorization": f"Bearer {source}"}, json=body)
        assert r.status_code == 200, r.text
        if run:
            run_task("release-matching")

    def releases(self):
        """(variant, how many sightings it has), oldest first."""
        return self.db.execute("SELECT r.variant_key, count(s.id) FROM release r LEFT JOIN sighting s"
                               " ON s.release_id = r.id GROUP BY r.id ORDER BY r.id").fetchall()

    def reasons(self):
        return [r for (r,) in self.db.execute("SELECT match_reason FROM sighting ORDER BY id")]

    def claim_state(self, claim):
        return self.db.execute("SELECT state FROM claim WHERE id = %s", (claim,)).fetchone()[0]

    def requeue(self):
        """What `enc0re reparse` does to sightings."""
        self.db.execute("UPDATE sighting SET match_status = 'pending', match_reason = NULL"
                        " WHERE match_status IN ('unresolved', 'ignored', 'matched')"
                        " AND match_reason IS DISTINCT FROM 'completed'")
        run_task("release-matching")


@pytest.fixture
def world(db, client):
    db.execute("INSERT INTO catalog_title (media_type, tmdb_id, title, imdb_id) VALUES"
               " ('tv', 1399, 'Show', NULL), ('movie', 603, 'Movie: Part', 'tt0133093'), ('movie', 700, 'Café Uncut', NULL)")
    db.execute("INSERT INTO catalog_season (series_id, season_number, name) VALUES (1399, 1, 'Season 1')")
    for source in "abcd":
        db.execute("INSERT INTO release_source (name, label, mode, token_hash) VALUES (%s, %s, 'trusted', %s)",
                   (source, source.upper(), hashlib.sha256(source.encode()).hexdigest()))
    set_setting(db, "matching.group_tags", ["GRP"])
    w = World(db, client)
    w.profile(PROFILE)
    return w


# ---------------------------------------------------------------- names

REPORTED = [
    ("a", "Movie: Part 1986 REPACK 2160p UHD BluRay DD+ 7.1 DV HDR x265-GRP"),
    ("a", "Movie: Part 1986 1080p BluRay DD+ 5.1 x264-GRP"),
    ("c", "Movie Part 1986 REPACK 2160p UHD BluRay DD+ 7.1 DV HDR x265-GRP"),
    ("d", "Movie Part 1986 BluRay 1080p DDP 5 1 x264-GRP"),
    ("d", "Movie Part 1986 REPACK UHD BluRay 2160p DDP 7 1 DV HDR x265-GRP"),
]


def test_reported_duplicates(world):
    for i, (source, name) in enumerate(REPORTED):
        world.post(source, name, first=i + 1)
    assert world.releases() == [(DV, 3), (SDR, 2)]


@pytest.mark.parametrize("a, b", [
    ("Movie Part 2020 1080p x264-GRP", "Movie: Part (2020) 1080p x264-GRP"),
    ("Movie's Part 2020 1080p x264-GRP", "Movies.Part.2020.1080p.x264-GRP"),
    ("Movie & Part 2020 1080p x264-GRP", "Movie &amp; Part 2020 1080p x264-GRP"),
    ("Movie & Part 2020 1080p x264-GRP", "Movie and Part 2020 1080p x264-GRP"),
    ("Movie Part 2020 1080p BluRay x264-GRP", "Movie Part 2020 BluRay 1080p x264-GRP"),
    ("Movie Part 2020 1080p DD+ 5.1 x264-GRP", "Movie Part 2020 1080p DDP5.1 x264-GRP"),
    ("Movie Part 2020 1080p DD+ 5.1 x264-GRP", "Movie Part 2020 1080p E-AC-3 5.1 x264-GRP"),
    ("Movie Part 2020 1080p DDPA 5.1 x264-GRP", "Movie Part 2020 1080p DDP 5.1 Atmos x264-GRP"),
    ("Movie Part 2020 1080p WEB-DL H.264-GRP", "Movie Part 2020 1080p WEB DL H 264-GRP"),
    ("Movie Part 2020 1080p WEB-DL H.264-GRP", "Movie Part 2020 1080p WEBDL AVC-GRP"),
    ("Movie Part 2020 1080p Blu-ray x264-GRP", "Movie Part 2020 1080p BluRay x264-GRP"),
    ("Movie Part 2020 2160p HDR10+ x265-GRP", "Movie Part 2020 2160p HDR10Plus x265-GRP"),
    ("Movie Part 2020 2160p DV HDR x265-GRP", "Movie Part 2020 2160p DoVi HDR10 x265-GRP"),
    ("Movie Part 2020 2160p REMUX HDR H.265-GRP", "Movie Part 2020 2160p REMUX HDR HEVC-GRP"),
    ("Movie Part 2020 1080p x264-GRP", "Movie Part 2020 1080p x264-GRP (1)"),
    ("Movie Part 2020 1080p x264-GRP", "Movie Part 2020 1080p x264-GRP.mkv [site]"),
    ("Movie Part 2020 1080p x264-GRP", "Movie Part 2020 1080p x264 - GRP"),
])
def test_one_release(world, a, b):
    world.post("a", a)
    world.post("b", b)
    assert [n for _, n in world.releases()] == [2], world.reasons()


def test_season_spelling(world):
    world.post("a", "Show S01 1080p WEB-DL x264-GRP", ids=SHOW)
    world.post("b", "Show Season 1 1080p WEB-DL x264-GRP", ids=SHOW)
    assert world.releases() == [(SDR, 2)]


BASE = "Movie Part 2020 2160p UHD BluRay DDP 5.1 HDR10 x265-GRP"


@pytest.mark.parametrize("old, new", [
    ("x265", "REPACK x265"), ("x265", "PROPER x265"), ("x265", "REPACK2 x265"), ("HDR10", "HDR10+"), ("HDR10", "DV"),
    ("HDR10", "DV HDR10"), ("5.1", "7.1"), ("5.1", "5.1 Atmos"), ("DDP", "DD"), ("x265", "H.265"),
    ("UHD BluRay", "WEB-DL"), ("BluRay", "BluRay REMUX"),
])
def test_different_releases(world, old, new):
    world.post("a", BASE)
    world.post("b", BASE.replace(old, new))
    assert [n for _, n in world.releases()] == [1, 1]


def test_dv_is_not_dv_hdr(world):
    world.post("a", "Movie Part 2020 2160p DV x265-GRP")
    world.post("b", "Movie Part 2020 2160p DV HDR x265-GRP")
    assert world.releases() == [(DV, 1), (DV, 1)]  # two releases of one variant


# ---------------------------------------------------------------- Dolby Vision


@pytest.mark.parametrize("tag, completes", [
    ("DV", DV), ("DV HDR", DV), ("DV HDR10", DV), ("DV HDR10+", DV_HDR10PLUS), ("HDR", HDR), ("HDR10+", HDR10PLUS),
])
def test_which_claim_a_range_completes(world, tag, completes):
    claims = {v: world.claim(v) for v in (DV, HDR, HDR10PLUS, DV_HDR10PLUS)}
    world.post("a", f"Movie Part 2020 2160p {tag} x265-GRP")
    done = [v for v, c in claims.items() if world.claim_state(c) == "completed"]
    assert done == [completes]
    assert world.releases() == [(completes, 1)]


@pytest.mark.parametrize("claimed", [None, HDR, DV])
def test_open_claims_do_not_change_the_reading(world, claimed):
    if claimed:
        world.claim(claimed)
    world.post("a", "Movie: Part 2020 2160p DV HDR x265-GRP")
    world.post("b", "Movie Part 2020 2160p DV HDR x265-GRP")
    assert world.releases() == [(DV, 2)]


# ---------------------------------------------------------------- renames and ghosts


def test_a_renamed_item_leaves_no_ghost(world):
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.post("a", "Movie Part 2020 REPACK 1080p x264-GRP")
    assert world.releases() == [(SDR, 1)]


def test_a_rename_leaves_the_other_trackers_release(world):
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.post("b", "Movie Part 2020 1080p x264-GRP")
    world.post("a", "Movie Part 2020 REPACK 1080p x264-GRP")
    assert world.releases() == [(SDR, 1), (SDR, 1)]


def test_a_copy_joining_while_the_release_empties(world):
    """The last sighting leaves a release just as another one joins it."""
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.post("b", "Movie Part 2020 PROPER 1080p x264-GRP")
    old = world.db.execute("SELECT release_id FROM sighting ORDER BY id LIMIT 1").fetchone()[0]
    world.post("a", "Movie Part 2020 REPACK 1080p x264-GRP", run=False)
    with psycopg.connect(db_url(conftest.DB_NAME)) as joining, ThreadPoolExecutor(1) as pool:
        joining.execute("UPDATE sighting SET release_id = %s WHERE raw_name LIKE '%%PROPER%%'", (old,))
        matching = pool.submit(run_task, "release-matching")
        assert eventually(lambda: world.db.execute(
            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database()"
            " AND wait_event_type = 'Lock')").fetchone()[0], 20)
        joining.commit()
        matching.result()
    assert world.db.execute("SELECT count(*) FROM sighting WHERE release_id = %s", (old,)).fetchone()[0] == 1


def test_corrected_to_another_group(world):
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.post("a", "Movie Part 2020 1080p x264-OTHER")
    assert world.releases() == []


def test_renamed_after_completing(world):
    claim = world.claim(SDR)
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.post("a", "Movie Part 2020 1080p BluRay x264-GRP")
    world.post("b", "Movie Part 2020 1080p BluRay x264-GRP")
    assert world.claim_state(claim) == "completed"
    assert world.releases() == [(SDR, 2)]


# ---------------------------------------------------------------- existing duplicates


def split(world):
    """The reported entries as an older version stored them: five releases."""
    for i, (source, name) in enumerate(REPORTED):
        world.post(source, name, first=i + 1, run=False)
        variant = SDR if "1080p" in name else HDR if i == 2 else DV
        rid = world.db.execute(
            "INSERT INTO release (media_type, tmdb_id, variant_key, title_snapshot, name, name_key)"
            " VALUES ('movie', 603, %s, 'x', %s, %s) RETURNING id", (variant, name, f"old-{i}")).fetchone()[0]
        world.db.execute("UPDATE sighting SET match_status = 'matched', match_reason = 'no_active_claim',"
                         " release_id = %s WHERE raw_name = %s", (rid, name))


def test_reparse_merges_what_is_there(world):
    split(world)
    assert len(world.releases()) == 5
    world.requeue()
    assert world.releases() == [(DV, 3), (SDR, 2)]
    before = world.db.execute("SELECT id, release_id FROM sighting ORDER BY id").fetchall()
    world.requeue()  # again: nothing moves
    assert world.db.execute("SELECT id, release_id FROM sighting ORDER BY id").fetchall() == before


def test_reparse_keeps_the_release_that_completed_a_claim(world):
    split(world)
    claim = world.claim(DV)
    last, sighting = world.db.execute("SELECT release_id, id FROM sighting ORDER BY id DESC LIMIT 1").fetchone()
    world.db.execute("UPDATE sighting SET match_reason = 'completed' WHERE id = %s", (sighting,))
    world.db.execute("UPDATE claim SET state = 'completed', closed_at = now(), completed_release_id = %s,"
                     " completed_sighting_id = %s WHERE id = %s", (last, sighting, claim))
    world.requeue()
    assert dict(world.db.execute("SELECT release_id, count(*) FROM sighting GROUP BY 1").fetchall())[last] == 3
    assert len(world.releases()) == 2


# ---------------------------------------------------------------- one release, read differently


def test_a_managers_correction_covers_later_copies(world):
    world.profile(WITH_CUTS)
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.db.execute("UPDATE sighting SET resolved_evidence = '{\"attributes\": {\"cut\": \"extended\"}}',"
                     " confirmed_at = now(), match_status = 'pending'")
    run_task("release-matching")
    world.post("b", "Movie Part 2020 1080p x264-GRP")
    assert world.releases() == [("cut=extended|" + SDR, 2)]
    world.requeue()
    assert world.releases() == [("cut=extended|" + SDR, 2)]


def test_different_tracker_details(world):
    world.post("a", "Movie Part 2020 2160p DV x265-GRP")
    world.post("b", "Movie Part 2020 2160p DV x265-GRP", evidence={"dynamic_range": "sdr"})
    assert world.releases() == [(DV, 2)]


def test_the_same_name_on_another_title_still_goes_to_review(world):
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    world.post("b", "Movie Part 2020 1080p x264-GRP", ids={"tmdb": {"media_type": "movie", "id": 700}})
    assert world.reasons() == ["no_active_claim", "release_conflict"]


@pytest.mark.parametrize("b", ["Movie Part 2020 Extended 1080p x264-GRP", "Movie: Part 2020 Extended 1080p x264-GRP"])
def test_a_cut_added_later(world, client, b):
    world.post("a", "Movie Part 2020 Extended 1080p x264-GRP")
    make_user(world.db, "root", "admin")
    login(client, "root")
    assert client.put("/api/variant-profile", json=WITH_CUTS).status_code == 200
    world.post("b", b)
    assert world.releases() == [("cut=extended|" + SDR, 2)]


def test_dropping_a_variant_keeps_what_was_recorded(world, client):
    world.post("a", "Movie Part 2020 1080p x264-GRP")
    make_user(world.db, "root", "admin")
    login(client, "root")
    smaller = copy.deepcopy(PROFILE)
    smaller["variants"] = smaller["variants"][1:]
    assert client.put("/api/variant-profile", json=smaller).status_code == 200
    run_task("release-matching")
    assert world.reasons() == ["no_active_claim"]
    assert world.releases() == [(SDR, 1)]


def test_a_members_new_cut(world, client):
    world.profile(WITH_CUTS)
    world.post("a", "Movie Part 2020 Redux 1080p x264-GRP")
    login(client, "ann")
    assert client.post("/api/qualifiers/cut/values", json={"label": "Redux"}).status_code == 201
    world.post("b", "Movie: Part 2020 Redux 1080p x264-GRP")
    assert world.releases() == [("cut=redux|" + SDR, 2)]


def test_accented_title(world):
    world.profile(WITH_CUTS)
    ids = {"tmdb": {"media_type": "movie", "id": 700}}
    world.post("a", "Café Uncut 2020 1080p x264-GRP", ids=ids)
    world.post("b", "Cafe Uncut 2020 1080p x264-GRP", ids=ids)
    assert world.releases() == [(SDR, 2)]


# ---------------------------------------------------------------- lists


def test_search_finds_every_trackers_name(world, client):
    world.post("a", "Movie: Part 2020 1080p DD+ 5.1 x264-GRP")
    world.post("b", "Movie Part 2020 DDP 5 1 1080p x264-GRP")
    login(client, "ann")
    for q in ("DD+ 5.1", "DDP 5 1"):
        assert client.get("/api/releases", params={"q": q}).json()["total"] == 1


def test_each_tracker_keeps_its_own_name(world, client):
    """Merged releases say what every tracker calls them, and show the details
    the names give, wherever members see releases."""
    world.db.execute("UPDATE catalog_title SET title = 'Charlotte''s Web' WHERE tmdb_id = 603")
    ours = "Charlottes Web 1999 REPACK 2160p UHD BluRay DD+ 7.1 DV HDR x265-GRP"
    theirs = "Charlottes.Web.1999.REPACK.UHD.BluRay.2160p.DDP.7.1.DV.HDR.x265-GRP"
    world.post("a", ours)
    world.post("b", theirs)
    login(client, "ann")
    rows = [
        client.get("/api/releases").json()["items"],
        client.get("/api/titles/movie/603/history").json()["releases"],
        client.get("/api/search", params={"q": "charlotte", "with_releases": True}).json()[0]["release_list"],
    ]
    for (release,) in rows:
        assert {s["source"]: s["name"] for s in release["seen_on"]} == {"a": ours, "b": theirs}
        assert release["details"] == {
            "resolution": "2160p", "dynamic_range": "DV HDR10", "source": "UHD BluRay", "video": "x265",
            "audio": "DDP 7.1", "cut": None, "version": "REPACK"}


def test_details_fall_back_to_the_variant(world, client):
    """A name that gives no range or cut leaves them to the variant; the rest stays blank."""
    world.profile(WITH_CUTS)
    world.post("a", "Movie.Part.1986.Extended.1080p-GRP")
    login(client, "ann")
    (release,) = client.get("/api/releases").json()["items"]
    assert release["details"] == {
        "resolution": "1080p", "dynamic_range": "SDR", "source": None, "video": None,
        "audio": None, "cut": "Extended", "version": None}
