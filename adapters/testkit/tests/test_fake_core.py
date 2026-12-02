"""The fake core's HTTP behaviour. Its validation rules are checked against the
real core in backend/tests/test_testkit.py."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest
from enc0re_testkit import FakeCore, check_registration

PUBLISHED = "2026-12-01T20:00:00+00:00"


def item(n, **over):
    return {
        "source_item_id": f"i{n}",
        "raw_name": f"Show.S01-GRP{n}",
        "published_at": PUBLISHED,
        **over,
    }


def call(core, method, path, body=None, token=None, raw=None):
    data = raw if raw is not None else (None if body is None else json.dumps(body).encode())
    req = urllib.request.Request(
        core.url + "/api/ingest/v1" + path,
        data=data,
        method=method,
        headers={"Authorization": f"Bearer {token or core.token}"},
    )
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


@pytest.fixture
def core():
    with FakeCore() as c:
        yield c


def test_source_and_auth(core):
    status, info = call(core, "GET", "/source")
    assert status == 200 and info["contracts"] == ["1.0"] and info["checkpoint"] is None
    status, answer = call(core, "GET", "/source", token="nope")
    assert status == 401 and answer["detail"]["code"] == "bad_token"


def test_batch_replay_update_and_checkpoint(core):
    body = {"contract": "1.0", "checkpoint": "c1", "sightings": [item(1), item(2)]}
    status, answer = call(core, "POST", "/sightings", body)
    assert status == 200 and (answer["created"], answer["checkpoint"]) == (2, "c1")
    # Same instant in another offset, an unknown field, upper-case slug: unchanged.
    again = [item(1, published_at="2026-12-01T21:00:00+01:00", new_field=1), item(2)]
    _, answer = call(core, "POST", "/sightings", {"contract": "1.0", "sightings": again})
    assert (answer["unchanged"], answer["checkpoint"]) == (2, "c1")
    changed = [item(1, raw_name="Renamed-GRP")]
    _, answer = call(core, "POST", "/sightings", {"contract": "1.0", "sightings": changed})
    assert answer["updated"] == 1


def test_refusals_store_nothing(core):
    bad = {"contract": "1.0", "checkpoint": "x", "sightings": [item(1), item(2, raw_name=" ")]}
    status, answer = call(core, "POST", "/sightings", bad)
    assert status == 422 and answer["detail"]["errors"][0]["index"] == 1
    status, answer = call(core, "POST", "/sightings", {"contract": "2.0", "sightings": [item(1)]})
    assert answer["detail"] == {
        "code": "unsupported_contract",
        "message": "Contract '2.0' is not supported.",
        "supported": ["1.0"],
    }
    status, _ = call(core, "POST", "/sightings", raw=b"{nope")
    assert status == 422
    status, answer = call(core, "POST", "/sightings", raw=b" " * (2 * 1024 * 1024 + 1))
    assert status == 413 and answer["detail"]["code"] == "batch_too_large"
    core.enabled = False
    status, answer = call(core, "POST", "/sightings", {"contract": "1.0", "sightings": [item(1)]})
    assert status == 403 and answer["detail"]["code"] == "source_disabled"
    assert core.sightings == {} and core.checkpoint is None


def test_injected_faults(core):
    body = {"contract": "1.0", "checkpoint": "c1", "sightings": [item(1)]}
    core.fail_post(1, "before_store")
    assert call(core, "POST", "/sightings", body)[0] == 503
    assert core.sightings == {}
    core.fail_post(1, "lost_response")
    with pytest.raises((ConnectionError, urllib.error.URLError)):
        call(core, "POST", "/sightings", body)
    assert set(core.sightings) == {"i1"} and core.checkpoint == "c1"


def test_check_registration():
    ok = {"contract": "1.0", "capabilities": {"release_source": {"contract": "1.0"}}}
    assert check_registration("my-source", ok) == []
    assert check_registration("my-source", lambda: ok) == []
    problems = check_registration(
        "Bad ID",
        {
            "contract": "2.0",
            "capabilities": {"completion_consumer": {"contract": "1.0"}},
            "config": [{"name": "lower", "type": "float"}],
        },
    )
    assert len(problems) == 5, problems
