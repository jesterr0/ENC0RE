"""The fake consumer core follows the core's contract 2.0 rules
(core/src/consumers.rs has the same acknowledgement cases)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import uuid

import pytest
from enc0re_testkit import ConsumerContractError, FakeConsumerCore, check_ack, sample_event

A = "5b0c2f9e-8d0f-4c56-9d55-6a3a0f0f6b1e"
B = "0c7e3d6a-2f4b-4a51-9a60-3f3c1e2b9d10"


def call(core, method, path, body=None, token=None):
    req = urllib.request.Request(
        core.url + "/api/consumer/v2" + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token or core.token}"},
    )
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, json.load(res)
    except urllib.error.HTTPError as exc:
        return exc.code, json.load(exc)


def test_ack_rules():
    assert check_ack({"delivered": [A], "failed": [{"event_id": B, "error": " boom "}]}) == (
        [A],
        [(B, "boom")],
    )
    assert check_ack({}) == ([], [])
    with pytest.raises(ConsumerContractError) as exc:
        check_ack({"delivered": [A, "x"], "failed": [{"event_id": A}], "extra": 1})
    assert exc.value.code == "invalid_ack"
    assert [e["field"] for e in exc.value.errors] == [
        "extra",
        "delivered.1",
        "failed.0.event_id",
        "failed.0.error",
    ]
    for bad in ([], {"delivered": "x"}, {"delivered": [str(uuid.uuid4()) for _ in range(501)]}):
        with pytest.raises(ConsumerContractError):
            check_ack(bad)


def test_lease_ack_and_redelivery():
    with FakeConsumerCore() as core:
        first, second = sample_event(), sample_event()
        core.queue(first, second)
        assert call(core, "GET", "/consumer")[1]["contracts"] == ["2.0", "2.1"]
        status, page = call(core, "GET", "/events?limit=1")
        assert (status, [e["event_id"] for e in page["events"]]) == (200, [first["event_id"]])
        assert [e["event_id"] for e in call(core, "GET", "/events")[1]["events"]] == [
            second["event_id"]
        ]
        assert call(core, "GET", "/events")[1]["events"] == []
        unknown = str(uuid.uuid4())
        answer = call(
            core,
            "POST",
            "/acks",
            {
                "delivered": [first["event_id"], unknown],
                "failed": [{"event_id": second["event_id"], "error": "x"}],
            },
        )[1]
        assert answer == {"delivered": 1, "failed": 1, "ignored": [unknown]}
        core.expire_leases()
        assert [e["event_id"] for e in call(core, "GET", "/events")[1]["events"]] == [
            second["event_id"]
        ]
        assert core.failures() == {second["event_id"]: ["x"]}


def test_refusals():
    with FakeConsumerCore() as core:
        assert call(core, "GET", "/events", token="cc_wrong")[1]["detail"]["code"] == "bad_token"
        assert call(core, "GET", "/events?limit=101")[1]["detail"]["code"] == "invalid_query"
        core.enabled = False
        assert call(core, "GET", "/events") == (
            403,
            {"detail": {"code": "consumer_disabled", "message": "This consumer is disabled."}},
        )
        assert call(core, "GET", "/consumer")[0] == 200


def test_status_and_log_reports():
    with FakeConsumerCore() as core:
        report = {"key": "webhook", "label": "Chat webhook", "state": "degraded", "detail": "Slow"}
        assert call(core, "POST", "/status", report) == (
            200,
            {"key": "webhook", "state": "degraded"},
        )
        assert core.statuses == {"webhook": report}
        status, answer = call(core, "POST", "/status", {**report, "state": "fine"})
        assert (status, answer["detail"]["code"]) == (422, "invalid_status")
        entry = {"level": "error", "at": "2026-01-01T10:00:00Z", "logger": "x", "message": "boom"}
        assert call(core, "POST", "/logs", {"entries": [entry]}) == (
            200,
            {"stored": 1, "dropped": 0},
        )
        assert core.logs == [entry]
        status, answer = call(core, "POST", "/logs", {"entries": [{**entry, "level": "info"}]})
        assert (status, answer["detail"]["code"]) == (422, "invalid_logs")
        assert call(core, "POST", "/status", report, token="cc_wrong")[0] == 401
        core.enabled = False
        assert call(core, "POST", "/logs", {"entries": [entry]})[0] == 200
