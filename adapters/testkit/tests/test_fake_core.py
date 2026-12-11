"""The fake core's HTTP behaviour. Its validation rules are checked against the
real core in backend/tests/test_testkit.py."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest
from enc0re_testkit import SUPPORTED_CONTRACTS, FakeCore, check_registration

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
    assert (
        status == 200
        and info["contracts"] == list(SUPPORTED_CONTRACTS)
        and info["checkpoint"] is None
    )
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
        "supported": list(SUPPORTED_CONTRACTS),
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


def withdraw(core, ids, **over):
    return call(core, "POST", "/withdrawals", {"contract": "1.0", "source_item_ids": ids, **over})


def test_withdrawals_items_and_restore(core):
    call(core, "POST", "/sightings", {"contract": "1.0", "sightings": [item(i) for i in range(10)]})
    assert withdraw(core, ["i1", "i2", "nope"]) == (
        200,
        {"contract": "1.0", "withdrawn": 2, "unknown": 1, "already_withdrawn": 0},
    )
    assert withdraw(core, ["i1"])[1]["already_withdrawn"] == 1
    assert core.snapshot()["i1"]["withdrawn"] is True
    assert "withdrawn" not in core.snapshot()["i0"]

    status, page = call(core, "GET", "/items?limit=3")
    assert (status, page["source_item_ids"]) == (200, ["i0", "i3", "i4"])
    rest = call(core, "GET", f"/items?cursor={page['next_cursor']}")[1]
    assert rest["source_item_ids"] == ["i5", "i6", "i7", "i8", "i9"]
    assert rest["next_cursor"] is None
    assert call(core, "GET", "/items?cursor=x")[0] == 422

    # Sent again: restored, counted as updated.
    answer = call(core, "POST", "/sightings", {"contract": "1.0", "sightings": [item(1)]})[1]
    assert answer["updated"] == 1 and "i1" in core.live_ids()


def test_withdrawal_refusals(core):
    call(core, "POST", "/sightings", {"contract": "1.0", "sightings": [item(i) for i in range(10)]})
    status, answer = withdraw(core, ["i0", "i1", "i2"])
    assert status == 409 and answer["detail"]["code"] == "mass_withdrawal"
    assert withdraw(core, ["i0", "i1", "i2"], force=True)[0] == 200
    assert withdraw(core, ["i4"], contract="2.0")[0] == 422
    assert withdraw(core, [])[0] == 422
    core.enabled = False
    assert withdraw(core, ["i4"])[0] == 403


def rq(n, **over):
    base = {"source_item_id": f"r{n}", "name": f"Movie {n} 2010", "requested_at": PUBLISHED}
    base.update(over)
    return base


def send_requests(core, *items):
    return call(core, "POST", "/requests", {"contract": "1.0", "requests": list(items)})


def test_requests_replay_withdraw_and_restore(core):
    status, answer = send_requests(core, rq(1), rq(2, reward={"amount": 5, "unit": "BON"}))
    assert (status, answer["created"]) == (200, 2)
    assert send_requests(core, rq(1))[1]["unchanged"] == 1
    assert send_requests(core, rq(1, status="filled"))[1]["updated"] == 1
    assert core.request_snapshot()["r2"]["reward"] == {"amount": 5, "unit": "BON"}
    assert core.sightings == {}

    body = {"contract": "1.0", "source_item_ids": ["r1", "nope"]}
    assert call(core, "POST", "/request-withdrawals", body)[1] == {
        "contract": "1.0",
        "withdrawn": 1,
        "unknown": 1,
        "already_withdrawn": 0,
    }
    assert call(core, "GET", "/request-items")[1]["source_item_ids"] == ["r2"]
    assert send_requests(core, rq(1, status="filled"))[1]["updated"] == 1
    assert "withdrawn" not in core.request_snapshot()["r1"]


def test_request_refusals(core):
    assert call(core, "POST", "/requests", {"contract": "2.0", "requests": [rq(1)]})[0] == 422
    assert send_requests(core, rq(1, status="closed"))[0] == 422
    # Under 20 live requests the 30% guard doesn't apply.
    send_requests(core, *[rq(i) for i in range(10)])
    body = {"contract": "1.0", "source_item_ids": [f"r{i}" for i in range(5)]}
    assert call(core, "POST", "/request-withdrawals", body)[0] == 200
    send_requests(core, *[rq(i) for i in range(30)])
    body = {"contract": "1.0", "source_item_ids": [f"r{i}" for i in range(10)]}
    status, answer = call(core, "POST", "/request-withdrawals", body)
    assert status == 409 and answer["detail"]["code"] == "mass_withdrawal"


def test_fake_core_accepts_log_reports():
    import json
    import urllib.error
    import urllib.request

    def post(core, body):
        req = urllib.request.Request(
            core.url + "/api/ingest/v1/logs",
            json.dumps(body).encode(),
            {"Authorization": f"Bearer {core.token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    entry = {"at": "2026-12-11T10:00:00Z", "level": "error", "logger": "x", "message": "boom"}
    with FakeCore() as core:
        assert post(core, {"entries": [entry]}) == (200, {"stored": 1, "dropped": 0})
        assert core.logs == [entry]
        status, answer = post(core, {"entries": [{**entry, "level": "info"}]})
        assert status == 422 and answer["detail"]["code"] == "invalid_logs"
