"""Genres, variants, qualifiers and custom values, catalog status and refresh
(from backend/tests/test_qualifiers.py, test_variants.py, test_catalog_sync.py)."""

import json

from conftest import login, make_user

RES = {
    "key": "res",
    "label": "Resolution",
    "values": [{"key": "1080p", "label": "1080p"}, {"key": "2160p", "label": "2160p"}],
}
DR = {
    "key": "dr",
    "label": "Dynamic range",
    "values": [
        {"key": "sdr", "label": "SDR"},
        {"key": "hdr", "label": "HDR"},
        {"key": "dv", "label": "DV"},
    ],
    "default": "sdr",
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
EXTRA = {"key": "extra", "label": "Extra", "values": [{"key": "imax", "label": "IMAX"}]}
QUALIFIED = {
    "attributes": [RES],
    "variants": [{"res": "1080p"}, {"res": "2160p"}],
    "qualifiers": [CUT, EXTRA],
}


def use_profile(db, definition, version=2):
    db.execute(
        "INSERT INTO variant_profile (version, definition) VALUES (%s, %s::jsonb)",
        (version, json.dumps(definition)),
    )


def member(client, db, name="ann"):
    make_user(db, name)
    login(client, name)


def test_routes_need_a_session(client):
    for path in ["/api/variants", "/api/qualifiers", "/api/catalog/status", "/api/genres?media_type=tv"]:
        assert client.get(path).status_code == 401, path


def test_variants_in_profile_order(client, db):
    member(client, db)
    assert client.get("/api/variants").json() == [
        {"key": "res=1080p", "label": "1080p"},
        {"key": "res=2160p", "label": "2160p"},
    ]
    use_profile(db, {
        "attributes": [RES, DR],
        "variants": [{"res": "2160p", "dr": "dv"}, {"res": "1080p", "dr": "sdr"}],
    })
    assert client.get("/api/variants").json() == [
        {"key": "dr=dv|res=2160p", "label": "2160p · DV"},
        {"key": "dr=sdr|res=1080p", "label": "1080p · SDR"},
    ]


def test_genres(client, db):
    member(client, db)
    db.execute(
        "INSERT INTO catalog_genre (media_type, id, name) VALUES"
        " ('tv', 2, 'Drama'), ('tv', 1, 'Comedy'), ('movie', 3, 'Action'), ('tv', 4, NULL)"
    )
    r = client.get("/api/genres", params={"media_type": "tv"})
    assert r.json() == [{"id": 1, "name": "Comedy"}, {"id": 2, "name": "Drama"}, {"id": 4, "name": None}]
    assert client.get("/api/genres", params={"media_type": "person"}).status_code == 422
    assert client.get("/api/genres").status_code == 422


def test_qualifiers_endpoint(client, db):
    member(client, db)
    assert client.get("/api/qualifiers").json() == []
    use_profile(db, QUALIFIED)
    r = client.get("/api/qualifiers")
    assert [q["key"] for q in r.json()] == ["cut", "extra"]
    assert r.json()[0]["values"][0] == {
        "key": "directors",
        "label": "Director's Cut",
        "aliases": ["Directors Edition"],
        "custom": False,
    }
    # Browse availability stays on base variants.
    assert [v["key"] for v in client.get("/api/variants").json()] == ["res=1080p", "res=2160p"]


def add_custom(client, label, aliases=(), qualifier="cut"):
    return client.post(f"/api/qualifiers/{qualifier}/values", json={"label": label, "aliases": list(aliases)})


def test_a_member_adds_a_cut(client, db):
    member(client, db)
    use_profile(db, QUALIFIED)
    r = add_custom(client, "Redux", ["Redux Cut"])
    assert r.status_code == 201, r.text
    assert r.json() == {"key": "redux", "label": "Redux", "aliases": ["Redux Cut"], "custom": True}
    cuts = next(q for q in client.get("/api/qualifiers").json() if q["key"] == "cut")
    assert cuts["values"][-1] == {"key": "redux", "label": "Redux", "aliases": ["Redux Cut"], "custom": True}
    stored = db.execute("SELECT definition FROM variant_profile ORDER BY version DESC LIMIT 1").fetchone()[0]
    assert "redux" not in json.dumps(stored)


def test_custom_values_are_shared_and_never_duplicate_a_listed_cut(client, db):
    member(client, db)
    use_profile(db, QUALIFIED)
    assert add_custom(client, "Redux").status_code == 201
    same = add_custom(client, "redux!")
    assert same.status_code == 200 and same.json()["key"] == "redux"
    listed = add_custom(client, "Directors Cut")
    assert listed.status_code == 200
    assert listed.json() == {"key": "directors", "label": "Director's Cut",
                             "aliases": ["Directors Edition"], "custom": False}
    with client.browser() as bob:
        member(bob, db, "bob")
        assert add_custom(bob, "REDUX").json()["key"] == "redux"
    assert db.execute("SELECT count(*) FROM custom_qualifier_value").fetchone()[0] == 1


def test_bad_custom_values_are_refused(client, db):
    member(client, db)
    use_profile(db, QUALIFIED)
    r = add_custom(client, "Redux", qualifier="nope")
    assert r.status_code == 404
    assert r.json() == {"detail": "Unknown qualifier."}
    r = add_custom(client, "!!!")
    assert r.status_code == 422
    assert r.json() == {"detail": "Use letters or digits in the name."}
    assert add_custom(client, "x" * 41).status_code == 422
    r = add_custom(client, "Redux", [" "])
    assert r.status_code == 422
    assert r.json() == {"detail": "Use a name of 1 to 40 characters."}
    r = add_custom(client, "Redux", ["Extended Cut"])
    assert r.status_code == 409
    assert r.json() == {"detail": "'extended cut' is already a spelling of 'Extended'."}
    assert add_custom(client, "Redux", ["x"] * 17).status_code == 422
    assert db.execute("SELECT count(*) FROM custom_qualifier_value").fetchone()[0] == 0


def test_catalog_status(client, db, snapshot):
    member(client, db)
    snapshot("fresh", client.get("/api/catalog/status").json())
    # A failed refresh: the next attempt comes sooner.
    db.execute(
        "UPDATE catalog_sync_state SET last_error_at = '2026-12-01T10:00:00Z', last_error = 'boom',"
        " title_count = 5, season_count = 7, duration_seconds = 1.5"
    )
    body = client.get("/api/catalog/status").json()
    assert body["next_at"] == "2026-12-01T10:30:00Z"
    snapshot("failed", body)
    db.execute("UPDATE catalog_sync_state SET last_success_at = '2026-12-01T11:00:00.123Z'")
    assert client.get("/api/catalog/status").json()["next_at"] == "2026-12-01T17:00:00.123000Z"
    # A refresh in another session holds the sync lock.
    db.execute("SELECT pg_advisory_lock(7340003)")
    try:
        assert client.get("/api/catalog/status").json()["running"] is True
    finally:
        db.execute("SELECT pg_advisory_unlock(7340003)")
    assert client.get("/api/catalog/status").json()["running"] is False


def test_catalog_status_worker_check_in(client, db):
    member(client, db)
    db.execute("INSERT INTO worker_status (id) VALUES (1)")
    assert client.get("/api/catalog/status").json()["worker_checked_in"] is False
    db.execute("UPDATE worker_status SET heartbeat_at = now() - interval '2 minutes' WHERE id = 1")
    assert client.get("/api/catalog/status").json()["worker_checked_in"] is True


def test_refresh_is_for_admins(client, db):
    make_user(db, "boss", role="manager")
    make_user(db, "root", role="admin")
    login(client, "boss")
    assert client.post("/api/catalog/refresh").status_code == 403
    with client.browser() as admin:
        login(admin, "root")
        r = admin.post("/api/catalog/refresh")
        assert r.status_code == 202
        assert r.json()["requested_at"] is not None
    action = db.execute("SELECT action, target_type FROM activity_entry").fetchall()
    assert action == [("settings.catalog_refresh", "site")]
