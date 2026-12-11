"""Milestone 3.2: release sources, sightings, and the ingest contract."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text

from enc0re.models import ReleaseSource, Sighting
from tests.conftest import login, make_user

PUBLISHED = "2026-12-01T20:00:00+00:00"


def item(n: int | str = 1, **over) -> dict:
    base = {
        "source_item_id": f"item-{n}",
        "raw_name": f"Show.S01.2160p.WEB-DL.DV-GRP{n}",
        "published_at": PUBLISHED,
        "external_ids": {"tmdb": {"media_type": "tv", "id": 1399}},
    }
    base.update(over)
    return base


def batch(*items, checkpoint=None, contract="1.0") -> dict:
    body = {"contract": contract, "sightings": list(items)}
    if checkpoint is not None:
        body["checkpoint"] = checkpoint
    return body


@pytest.fixture
def manager(client, db):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    return client


def create_source(client, name="tracker", mode="trusted") -> dict:
    r = client.post("/api/sources", json={"name": name, "label": "Tracker", "mode": mode})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def token(manager) -> str:
    return create_source(manager)["token"]


def post(client, token, body):
    # A fresh header set: no cookie-derived CSRF token is needed.
    return client.post(
        "/api/ingest/v1/sightings",
        json=body,
        headers={"Authorization": f"Bearer {token}", "X-CSRF-Token": ""},
    )


def sightings(db):
    db.expire_all()
    return list(db.scalars(select(Sighting).order_by(Sighting.source_item_id)))


# ---------------------------------------------------------------- sources


def test_token_shown_once_and_only_hash_stored(manager, db):
    created = create_source(manager)
    assert created["token"].startswith("cs_")
    row = db.scalar(select(ReleaseSource))
    assert created["token"] not in row.token_hash
    listed = manager.get("/api/sources").json()
    assert listed[0]["name"] == "tracker" and "token" not in listed[0]


def test_source_names_are_unique(manager):
    create_source(manager)
    r = manager.post("/api/sources", json={"name": "tracker", "label": "Again"})
    assert r.status_code == 409


def test_sources_need_a_manager(client, db):
    make_user(db, "ann")
    assert client.get("/api/sources").status_code == 401
    login(client, "ann")
    assert client.get("/api/sources").status_code == 403
    r = client.post("/api/sources", json={"name": "x", "label": "X"})
    assert r.status_code == 403


def test_who_am_i(client, token):
    r = client.get("/api/ingest/v1/source", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200
    assert r.json() == {
        "name": "tracker",
        "label": "Tracker",
        "mode": "trusted",
        "trusted": True,
        "enabled": True,
        "checkpoint": None,
        "contracts": ["1.0"],
    }


@pytest.mark.parametrize("header", [None, "Bearer nope", "Basic abc", "Bearer "])
def test_bad_token(client, token, header):
    headers = {"Authorization": header} if header else {}
    r = client.post("/api/ingest/v1/sightings", json=batch(item()), headers=headers)
    assert r.status_code == 401
    assert r.json()["detail"]["code"] == "bad_token"


def test_rotate_token(manager, token):
    source_id = manager.get("/api/sources").json()[0]["id"]
    new = manager.post(f"/api/sources/{source_id}/rotate-token").json()["token"]
    assert post(manager, token, batch(item())).status_code == 401
    assert post(manager, new, batch(item())).status_code == 200


def test_disabled_source_stores_nothing(manager, token, db):
    source_id = manager.get("/api/sources").json()[0]["id"]
    manager.patch(f"/api/sources/{source_id}", json={"enabled": False})
    r = post(manager, token, batch(item(), checkpoint="c1"))
    assert r.status_code == 403
    assert r.json()["detail"]["code"] == "source_disabled"
    assert sightings(db) == []


# ---------------------------------------------------------------- batches


def test_batch_is_stored(manager, token, db):
    r = post(
        manager,
        token,
        batch(
            item(1, evidence={"group": "GRP", "scope": "season", "season": 1}),
            item(2, url="https://tracker.example/t/2", external_ids={"imdb": "tt0944947"}),
            checkpoint="page-2",
        ),
    )
    assert r.status_code == 200, r.text
    assert r.json() == {
        "contract": "1.0",
        "accepted": 2,
        "created": 2,
        "updated": 0,
        "unchanged": 0,
        "checkpoint": "page-2",
    }
    one, two = sightings(db)
    assert one.evidence == {"group": "GRP", "scope": "season", "season": 1}
    assert one.external_ids == {"tmdb": {"media_type": "tv", "id": 1399}}
    assert one.match_status == "pending"
    assert two.url == "https://tracker.example/t/2"
    source = manager.get("/api/sources").json()[0]
    assert source["last_batch_size"] == 2 and source["pending"] == 2


def test_replay_changes_nothing(manager, token, db):
    body = batch(item(1), item(2))
    post(manager, token, body)
    db.execute(text("UPDATE sighting SET match_status = 'ignored', match_reason = 'not_ours'"))
    db.commit()
    before = [(s.id, s.updated_at) for s in sightings(db)]

    r = post(manager, token, body)
    assert r.json()["unchanged"] == 2 and r.json()["created"] == 0
    after = sightings(db)
    assert [(s.id, s.updated_at) for s in after] == before
    # The match outcome survives a replay.
    assert {s.match_status for s in after} == {"ignored"}


def test_changed_item_is_matched_again(manager, token, db):
    post(manager, token, batch(item(1)))
    db.execute(text("UPDATE sighting SET match_status = 'unresolved', match_reason = 'x'"))
    db.commit()
    corrected = item(1, external_ids={"tmdb": {"media_type": "tv", "id": 1400}})
    r = post(manager, token, batch(corrected))
    assert r.json()["updated"] == 1
    (s,) = sightings(db)
    assert s.external_ids["tmdb"]["id"] == 1400
    assert (s.match_status, s.match_reason) == ("pending", None)


def test_completion_is_never_reopened_by_an_update(manager, token, db):
    post(manager, token, batch(item(1)))
    db.execute(text("UPDATE sighting SET match_status = 'matched', match_reason = 'completed'"))
    db.commit()
    r = post(manager, token, batch(item(1, raw_name="Renamed.S01.2160p-GRP")))
    assert r.json()["updated"] == 1
    (s,) = sightings(db)
    assert s.raw_name == "Renamed.S01.2160p-GRP"
    assert (s.match_status, s.match_reason) == ("matched", "completed")


def test_same_item_from_two_sources_is_kept_twice(manager, token, db):
    other = create_source(manager, name="mirror", mode="review")["token"]
    post(manager, token, batch(item(1)))
    post(manager, other, batch(item(1)))
    assert len(sightings(db)) == 2


def test_checkpoint_is_kept_when_omitted(manager, token):
    post(manager, token, batch(item(1), checkpoint="c1"))
    r = post(manager, token, batch(item(2)))
    assert r.json()["checkpoint"] == "c1"


# ---------------------------------------------------------------- validation


def errors(r) -> list[tuple]:
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["code"] == "invalid_batch"
    return [(e["index"], e["field"]) for e in detail["errors"]]


def test_invalid_batch_is_all_or_nothing(manager, token, db):
    r = post(
        manager,
        token,
        batch(
            item(1),
            item(2, published_at="2026-12-01T20:00:00"),  # no offset
            item(3, raw_name="   "),
            item(4, external_ids={"tmdb": {"id": 5}}),
            item(5, url="javascript:alert(1)"),
            item(6, evidence={"resolution": "Not A Slug!"}),
            checkpoint="should-not-move",
        ),
    )
    assert errors(r) == [
        (1, "published_at"),
        (2, "raw_name"),
        (3, "external_ids.tmdb.media_type"),
        (4, "url"),
        (5, "evidence.resolution"),
    ]
    assert sightings(db) == []
    assert manager.get("/api/sources").json()[0]["checkpoint"] is None


def test_duplicate_item_in_one_batch(manager, token):
    r = post(manager, token, batch(item(1), item(1)))
    assert errors(r) == [(1, "source_item_id")]


def test_batch_size_limits(manager, token):
    assert errors(post(manager, token, batch())) == [(None, "sightings")]
    r = post(manager, token, batch(*[item(i) for i in range(501)]))
    assert errors(r) == [(None, "sightings")]


def test_unsupported_contract(manager, token):
    r = post(manager, token, batch(item(1), contract="2.0"))
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "unsupported_contract"
    assert r.json()["detail"]["supported"] == ["1.0"]


def test_unknown_fields_are_ignored(manager, token, db):
    r = post(manager, token, {**batch(item(1, future_field=1)), "also_new": True})
    assert r.status_code == 200
    assert sightings(db)[0].raw_name.startswith("Show.S01")


def test_body_not_json_and_too_large(manager, token):
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    r = manager.post("/api/ingest/v1/sightings", content=b"{nope", headers=headers)
    assert r.status_code == 422
    r = manager.post(
        "/api/ingest/v1/sightings", content=b" " * (2 * 1024 * 1024 + 1), headers=headers
    )
    assert r.status_code == 413


def test_evidence_lists_and_attributes(manager, token, db):
    evidence = {"dynamic_range": ["DV", "hdr"], "attributes": {"lang": "en"}}
    assert post(manager, token, batch(item(1, evidence=evidence))).status_code == 200
    assert sightings(db)[0].evidence == {
        "dynamic_range": ["dv", "hdr"],
        "attributes": {"lang": "en"},
    }


def test_source_jobs_queue_and_restart(manager):
    from uuid import uuid4

    tracker = create_source(manager)
    other = create_source(manager, "other")
    queue = f"/api/source-jobs/{tracker['id']}/sweep"
    endpoint = "/api/ingest/v1/jobs"
    headers = {"Authorization": f"Bearer {tracker['token']}"}
    instance = str(uuid4())
    body = {"instance": instance, "jobs": {"sweep": {"label": "Sweep"}}}
    assert manager.post(queue).status_code == 404
    assert manager.put(endpoint, json=body, headers=headers).json() == {"pending": []}
    request = manager.post(queue).json()["queued"]
    assert manager.post(queue).json()["queued"] == request
    assert manager.put(
        endpoint, json=body, headers={"Authorization": f"Bearer {other['token']}"}
    ).json() == {"pending": []}
    body["jobs"]["sweep"].update(
        run_id=str(uuid4()), request_id=request["id"], started_at=request["at"], result="running"
    )
    assert manager.put(endpoint, json=body, headers=headers).json() == {"pending": []}
    assert manager.post(queue).json()["running"] is True
    replacement = {"instance": str(uuid4()), "jobs": {"sweep": {"label": "Sweep"}}}
    assert manager.put(endpoint, json=replacement, headers=headers).status_code == 200
    assert manager.put(endpoint, json=body, headers=headers).status_code == 409
    row = next(
        job for job in manager.get("/api/source-jobs").json() if job["source_id"] == tracker["id"]
    )
    assert row["result"] == "interrupted"
    assert (
        manager.patch(f"/api/sources/{tracker['id']}", json={"enabled": False}).status_code == 200
    )
    assert manager.post(queue).status_code == 409


def test_sighting_edits_clear_approval_but_replays_preserve_it(manager, db):
    token = create_source(manager, mode="review")["token"]
    original = batch(item())
    assert post(manager, token, original).status_code == 200
    sighting = sightings(db)[0]
    sighting.confirmed_at = datetime.now(UTC)
    sighting.confirmed_by = manager.get("/api/session").json()["user"]["id"]
    db.commit()

    assert post(manager, token, original).status_code == 200
    assert sightings(db)[0].confirmed_at is not None

    edited = batch(item(raw_name="Show.S01.1080p.WEB-DL-GRP"))
    assert post(manager, token, edited).status_code == 200
    sighting = sightings(db)[0]
    assert sighting.confirmed_at is None
    assert sighting.confirmed_by is None
