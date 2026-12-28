"""Release matching: sightings posted through the ingest API, matched by the
worker's release-matching task, and the request-matching task (from
backend/tests/test_match.py, test_request_matching.py, test_review_alerts.py).

Each test reads back what matching wrote (sightings, releases, claims, claim
events, outbox events, contribution entries) and compares it with the Python
core's through snapshots. Claim ids are replaced by the claim's name."""

import hashlib
import json

import pytest

from conftest import login, make_user, run_task, set_setting

T0 = "2026-11-20T12:00:00+00:00"
SHOW = {"tmdb": {"media_type": "tv", "id": 1399}}
MOVIE = {"tmdb": {"media_type": "movie", "id": 603}}
PACK = "Show.S01.2160p.WEB-DL.DV-GRP"
TOKENS = {"trusted": "cs_trusted", "review": "cs_review", "observe": "cs_observe"}


def at(hours: float) -> str:
    """T0 plus `hours`, as an RFC 3339 time."""
    from datetime import datetime, timedelta
    return (datetime.fromisoformat(T0) + timedelta(hours=hours)).isoformat()


@pytest.fixture
def world(db):
    db.execute(
        "INSERT INTO catalog_title (media_type, tmdb_id, title, original_title, imdb_id, release_date) VALUES"
        " ('tv', 1399, 'Show', 'Show', 'tt0944947', '2011-04-17'),"
        " ('movie', 603, 'Movie', 'The Original', 'tt0133093', '1999-03-31'),"
        " ('movie', 604, 'Uncut Gems', NULL, NULL, NULL),"
        " ('tv', 1400, 'Other Show', NULL, NULL, NULL)"
    )
    db.execute(
        "INSERT INTO catalog_season (series_id, season_number, name, episode_count) VALUES"
        " (1399, 1, 'Season 1', 10), (1399, 2, 'Season 2', NULL)"
    )
    ann = make_user(db, "ann")
    claims = {}
    for name, media_type, tmdb_id, season, variant in [
        ("season", "tv", 1399, 1, "res=2160p"),
        ("movie", "movie", 603, None, "res=1080p"),
    ]:
        claims[name] = db.execute(
            "INSERT INTO claim (member_id, media_type, tmdb_id, season_number, variant_key, title_snapshot,"
            " created_at) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (ann, media_type, tmdb_id, season, variant, "Snap " + name, T0),
        ).fetchone()[0]
    for mode, token in TOKENS.items():
        db.execute(
            "INSERT INTO release_source (name, label, mode, token_hash) VALUES (%s, %s, %s, %s)",
            (mode, mode.title() + " Source", mode, hashlib.sha256(token.encode()).hexdigest()),
        )
    set_setting(db, "matching.group_tags", ["GRP", " Other-Tag ", ""])
    set_setting(db, "matching.tolerance_hours", 6)
    return {"db": db, "claims": claims, "member": ann}


def post(client, mode, sightings):
    body = {"contract": "1.0", "sightings": [
        {"source_item_id": f"{mode}-{i}", "raw_name": name, "published_at": at(hours),
         "external_ids": ids, "evidence": evidence}
        for i, (name, ids, hours, evidence) in enumerate(sightings)
    ]}
    r = client.post("/api/ingest/v1/sightings", headers={"Authorization": f"Bearer {TOKENS[mode]}"}, json=body)
    assert r.status_code == 200, r.text


def s(name, ids=SHOW, hours=24, evidence=None):
    return (name, ids, hours, evidence or {})


def names(world, value):
    """Claim ids as the claim's name."""
    ids = {v: k for k, v in world["claims"].items()}
    return ids.get(value, value)


def outcome(world):
    db = world["db"]
    sightings = [
        {"item": item, "status": status, "reason": reason, "detail": detail, "parsed": parsed,
         "claim": names(world, claim), "release": release, "matched": matched, "alerted": alerted}
        for item, status, reason, detail, parsed, claim, release, matched, alerted in db.execute(
            "SELECT s.source_item_id, s.match_status, s.match_reason, s.match_detail, s.parsed, s.claim_id,"
            " r.name_key, s.matched_at IS NOT NULL, s.review_alerted_reason"
            " FROM sighting s LEFT JOIN release r ON r.id = s.release_id ORDER BY s.id")
    ]
    releases = [list(r) for r in db.execute(
        "SELECT name_key, name, media_type, tmdb_id, season_number, variant_key, title_snapshot, group_tag,"
        " published_at::text FROM release ORDER BY name_key")]
    claims = [
        [name, *rest] for name, *rest in (
            (names(world, c[0]), *c[1:]) for c in db.execute(
                "SELECT c.id, c.state, c.close_reason, c.completion_mode, r.name_key, s.source_item_id,"
                " c.closed_at IS NOT NULL, c.closed_by_id FROM claim c"
                " LEFT JOIN release r ON r.id = c.completed_release_id"
                " LEFT JOIN sighting s ON s.id = c.completed_sighting_id ORDER BY c.id"))
    ]
    events = [[names(world, c), kind, reason] for c, kind, reason in db.execute(
        "SELECT claim_id, kind, reason FROM claim_event ORDER BY id")]
    outbox = [p for (p,) in db.execute("SELECT payload - 'event_id' FROM outbox_event ORDER BY created_at, payload->>'type',"
        " (payload->'sighting'->>'id')::bigint, (payload->'claim'->>'id')::bigint")]
    points = [list(r) for r in db.execute(
        "SELECT kind, points::text, episodes, rule, earned_at IS NOT NULL FROM contribution_entry ORDER BY id")]
    return {"sightings": sightings, "releases": releases, "claims": claims, "events": events,
            "outbox": outbox, "points": points}


def snap(snapshot, world, label="outcome"):
    for key, value in outcome(world).items():
        snapshot(f"{label} {key}", json.loads(json.dumps(value, default=str)))


# ---------------------------------------------------------------- the decision table


def test_trusted_source_table(client, world, snapshot):
    post(client, "trusted", [
        s("Show.S01.2160p.WEB-DL-grp", hours=3),                     # tolerance window
        s(PACK, hours=-7),                                            # predates the claim
        s("Show.S01E05.2160p.WEB-DL-GRP"),                            # episode
        s("Show.S01.2160p.WEB-DL-NOPE"),                              # other group
        s("Show.S01.2160p.WEB-DL"),                                   # no group
        s("Show.S01.720p.WEB-DL-GRP"),                                # not claimable
        s("Show.S01.WEB-DL-GRP"),                                     # missing evidence
        s("Show.S01.2160p.WEB-DL.v2-GRP", evidence={"resolution": ["1080p", "2160p"]}),  # ambiguous
        s("Show.S02.2160p.WEB-DL-GRP"),                               # unclaimed season
        s("Show.S01.1080p.WEB-DL-GRP"),                               # unclaimed variant
        s("Show.S01-S02.2160p.WEB-DL-GRP"),                           # several seasons
        s("Show.2160p.WEB-DL-GRP"),                                   # no season marker
        s("Movie.S01.1080p-GRP", MOVIE),                              # movie with a season
        s("Show.S01.2160p.HDR-GRP", evidence={"scope": "movie"}),     # series said movie
        s("Show.S01.2160p.A-GRP", {}),                                # no ids
        s("Show.S01.2160p.B-GRP", {"tvdb": 121361}),                  # tvdb only
        s("Show.S01.2160p.C-GRP", {"imdb": "tt9999999"}),             # unknown imdb
        s("Show.S01.2160p.D-GRP", {**SHOW, "imdb": "tt0133093"}),     # ids disagree
        s("Show.S01E01.2160p-Other-Tag", evidence={"scope": "season", "season": 1}),  # completes
        s("Movie.1999.1080p.BluRay-GRP", {"imdb": "tt0133093"}, hours=7),             # completes
        s("Show.S01.2160p.WEB-DL.Again-GRP"),                         # claim already completed
        s("Show S01 2160p WEB-DL DV-GRP.mkv [site]"),                 # joins PACK's release by name
    ])
    run_task("release-matching")
    snap(snapshot, world)


def test_review_and_observe_sources(client, world, snapshot):
    post(client, "review", [s(PACK), s("Show.S02.2160p.WEB-DL-GRP"), s("Show.S01.WEB-DL-GRP")])
    post(client, "observe", [
        s(PACK + ".obs"), s("Show.S01.2160p.Window-GRP", hours=3), s("Show.S01.2160p.Early-GRP", hours=-7),
        s("Show.S02.2160p.WEB-DL.obs-GRP"), s("Show.S01.2160p.WEB-DL"), s("Show.S01.2160p.NOPE"),
        s("Show.S01.2160p.Amb-GRP", evidence={"resolution": ["1080p", "2160p"]}),
    ])
    run_task("release-matching")
    snap(snapshot, world)

    # A manager confirms the review-mode sighting: matched as trusted next time.
    db = world["db"]
    confirmer = make_user(db, "mod", "manager")
    db.execute("UPDATE sighting SET confirmed_at = now(), confirmed_by = %s, match_status = 'pending'"
               " WHERE source_item_id = 'review-0'", (confirmer,))
    run_task("release-matching")
    snap(snapshot, world, "confirmed")


def test_settings_change_the_outcome(client, world, snapshot):
    db = world["db"]
    set_setting(db, "matching.group_tags", [])
    post(client, "trusted", [s(PACK)])
    run_task("release-matching")
    snap(snapshot, world, "no tags")

    set_setting(db, "matching.group_tags", ["GRP"])
    set_setting(db, "matching.untagged", "ignore")
    set_setting(db, "matching.tolerance_hours", 30)
    set_setting(db, "claims.scopes", ["movie"])
    db.execute("UPDATE sighting SET match_status = 'pending'")
    post(client, "trusted", [s(PACK), s("Show.S01.2160p.NoTag"), s("Movie.1999.1080p.BluRay-GRP", MOVIE)])
    run_task("release-matching")
    snap(snapshot, world, "changed")


def test_catalog_titles_are_not_read_as_tags(client, world, snapshot):
    post(client, "trusted", [
        s("Uncut.Gems.2019.1080p.BluRay-GRP", {"tmdb": {"media_type": "movie", "id": 604}}),
        s("The.Original.1999.2160p-GRP", MOVIE),
    ])
    run_task("release-matching")
    snap(snapshot, world)


# ---------------------------------------------------------------- releases and layers

LAYERED = {
    "attributes": [
        {"key": "res", "label": "Resolution", "values": [
            {"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}]},
        {"key": "dr", "label": "Dynamic range", "default": "sdr", "values": [
            {"key": "sdr", "label": "SDR"},
            {"key": "hdr10", "label": "HDR10", "aliases": ["HDR"]},
            {"key": "dv", "label": "Dolby Vision", "aliases": ["DV", "DoVi"], "carries": ["hdr10"]}]},
    ],
    "variants": [{"res": "2160p", "dr": "hdr10"}, {"res": "2160p", "dr": "dv"}, {"res": "1080p", "dr": "sdr"}],
    "qualifiers": [{"key": "cut", "label": "Cut", "values": [
        {"key": "theatrical", "label": "Theatrical"}, {"key": "extended", "label": "Extended"}]}],
}


@pytest.fixture
def use_profile(db):
    """Make `definition` the current profile for one test. variant_profile is
    kept between tests, so the added version is removed afterwards."""
    first = db.execute("SELECT max(version) FROM variant_profile").fetchone()[0]

    def use(definition):
        db.execute("INSERT INTO variant_profile (version, definition)"
                   " SELECT max(version) + 1, %s::jsonb FROM variant_profile", (json.dumps(definition),))

    yield use
    db.execute("DELETE FROM variant_profile WHERE version > %s", (first,))


def test_layered_profile(client, world, snapshot, use_profile):
    db = world["db"]
    use_profile(LAYERED)
    db.execute("UPDATE claim SET variant_key = 'dr=dv|res=2160p' WHERE id = %s", (world["claims"]["season"],))
    db.execute("UPDATE claim SET variant_key = 'cut=extended|dr=sdr|res=1080p' WHERE id = %s",
               (world["claims"]["movie"],))
    post(client, "trusted", [
        s("Show.S01.2160p.DV.HDR10-GRP"),                     # both layers: the claim waits for DV
        s("Show.S02.2160p.HDR-GRP"),                          # HDR10 only
        s("Show.S02.2160p.DV.HDR-GRP"),                       # no claim: the carried value
        s("Movie.1999.1080p.Extended-GRP", MOVIE),            # completes the qualified claim
        s("Movie.1999.1080p.Theatrical.Extended-GRP", MOVIE), # two cuts
        s("Movie.1999.1080p.Directors.Cut-GRP", MOVIE),
        s("Movie.1999.2160p.HDR-GRP", MOVIE),
        s("Movie.1999.2160p-GRP", MOVIE),                     # sdr default: not claimable at 2160p
    ])
    run_task("release-matching")
    snap(snapshot, world, "first")

    # The same file read at another layer: a more specific reading moves the
    # release up; a less specific one joins it.
    post(client, "observe", [s("Show.S02.2160p.HDR-GRP", hours=30, evidence={"dynamic_range": "dv"}),
                             s("Show.S01.2160p.DV.HDR10-GRP", hours=30, evidence={"dynamic_range": "hdr10"})])
    run_task("release-matching")
    snap(snapshot, world, "layers")


def test_release_bound_to_other_work(client, world, snapshot):
    db = world["db"]
    post(client, "trusted", [s("Show.S02.2160p.WEB-DL-GRP")])
    run_task("release-matching")
    # The same name for another season, from another source: settled -> review.
    other = {"tmdb": {"media_type": "tv", "id": 1400}}
    post(client, "observe", [s("Show.S02.2160p.WEB-DL-GRP", other)])
    post(client, "review", [s("Show.S02.2160p.WEB-DL-GRP", other)])
    run_task("release-matching")
    snap(snapshot, world, "settled")
    # Requeued (a parser fix): nothing holds the release, so it moves.
    db.execute("UPDATE sighting SET match_status = 'pending', match_reason = NULL")
    db.execute("UPDATE sighting SET external_ids = %s::jsonb WHERE source_item_id = 'trusted-0'",
               (json.dumps({"tmdb": {"media_type": "tv", "id": 1400}}),))
    run_task("release-matching")
    snap(snapshot, world, "moved")


def test_resolved_evidence(client, world, snapshot):
    db = world["db"]
    manager = make_user(db, "boss", "manager")
    post(client, "trusted", [s("Something.Weird.WEB-DL-GRP", {}), s("Show.S01.WEB-DL-GRP"),
                             s("Show.S01.2160p.Stale-GRP")])
    run_task("release-matching")
    resolutions = {
        "trusted-0": {"title": {"media_type": "movie", "tmdb_id": 603}, "attributes": {"res": "1080p"},
                      "by": manager},
        "trusted-1": {"season": 1, "attributes": {"res": "2160p"}, "by": manager},
        "trusted-2": {"attributes": {"res": "720p", "gone": None}},
    }
    for item, resolved in resolutions.items():
        db.execute("UPDATE sighting SET resolved_evidence = %s::jsonb, match_status = 'pending'"
                   " WHERE source_item_id = %s", (json.dumps(resolved), item))
    run_task("release-matching")
    snap(snapshot, world)


def test_claim_edited_after_its_release(client, world):
    """A claim corrected after the release was recorded completes on the next pass."""
    db, claims = world["db"], world["claims"]

    def state(name):
        return db.execute(
            "SELECT c.state, c.completion_mode, s.source_item_id FROM claim c"
            " LEFT JOIN sighting s ON s.id = c.completed_sighting_id WHERE c.id = %s", (claims[name],)).fetchone()

    def reasons():
        return dict(db.execute("SELECT source_item_id, match_reason FROM sighting").fetchall())

    post(client, "observe", [s("Movie.1999.2160p.Other-GRP", MOVIE)])
    post(client, "trusted", [
        s("Movie.1999.2160p.Old-GRP", MOVIE, hours=-24),  # out before the claim was made
        s("Show.S02.2160p.WEB-DL-GRP"),
    ])
    run_task("release-matching")
    assert set(reasons().values()) == {"no_active_claim"}

    login(client, "ann")
    r = client.patch(f"/api/claims/{claims['movie']}", json={"variant_key": "res=2160p", "confirm": True})
    assert r.status_code == 200, r.text
    r = client.patch(f"/api/claims/{claims['season']}", json={"season_number": 2, "confirm": True})
    assert r.status_code == 200, r.text
    run_task("release-matching")
    assert state("season") == ("completed", "automatic", "trusted-1")
    # Neither an observe source nor an older release completes the movie claim.
    assert state("movie") == ("active", None, None)
    assert reasons() == {"observe-0": "no_active_claim", "trusted-0": "no_active_claim", "trusted-1": "completed"}


def test_contribution_points(client, world, snapshot):
    db = world["db"]
    set_setting(db, "contribution.enabled", True)
    set_setting(db, "contribution.rules", [
        {"label": "UHD", "match": {"res": "2160p"}, "episode": 0.35},
        {"label": "Default", "match": {}, "movie": 1.5, "episode": 0.5},
    ])
    post(client, "trusted", [s(PACK), s("Movie.1999.1080p.BluRay-GRP", MOVIE)])
    run_task("release-matching")
    snap(snapshot, world)


# ---------------------------------------------------------------- withdrawals and alerts


def test_review_alerts(client, world, snapshot):
    db = world["db"]
    db.execute("INSERT INTO consumer (name) VALUES ('ops')")
    db.execute("INSERT INTO consumer_subscription (consumer, event_type) VALUES ('ops', 'ops.claim_review'),"
               " ('ops', 'ops.review_summary')")
    post(client, "trusted", [s("Show.S01.2160p.WEB-DL-grp", hours=3), s("Show.S01.WEB-DL-GRP"),
                             s("Show.S01.2160p.WEB-DL")])
    post(client, "review", [s(PACK)])
    run_task("release-matching")
    snap(snapshot, world, "few")
    # Matched again for the same reason: quiet.
    db.execute("UPDATE sighting SET match_status = 'pending'")
    run_task("release-matching")
    snap(snapshot, world, "again")
    # More than five at once: one summary.
    post(client, "trusted", [s(f"Show.S01.WEB-DL.N{i}-GRP") for i in range(3, 10)])
    run_task("release-matching")
    snap(snapshot, world, "summary")
