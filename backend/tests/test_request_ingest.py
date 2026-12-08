"""Tracker requests in, release source contract 1.4 (docs/scope/request-sources.md)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select, update

from enc0re.models import TrackerRequest
from tests.test_ingest import create_source, item, manager, post, token  # noqa: F401

REQUESTED = "2026-12-01T20:00:00+00:00"
AUTH = {"X-CSRF-Token": ""}


def req(n: int | str = 1, **over) -> dict:
    base = {
        "source_item_id": f"req-{n}",
        "name": f"Movie {n} 2010 2160p",
        "requested_at": REQUESTED,
        "url": f"https://tracker.example/requests/{n}",
        "external_ids": {"tmdb": {"media_type": "movie", "id": 550}},
    }
    base.update(over)
    return base


def call(client, tok, method, path, body=None, **params):
    headers = {"Authorization": f"Bearer {tok}", **AUTH}
    return client.request(
        method, f"/api/ingest/v1/{path}", json=body, params=params, headers=headers
    )


def send(client, tok, *items, contract="1.4"):
    return call(client, tok, "POST", "requests", {"contract": contract, "requests": list(items)})


def rows(db) -> list[TrackerRequest]:
    db.expire_all()
    return list(db.scalars(select(TrackerRequest).order_by(TrackerRequest.source_item_id)))


# ---------------------------------------------------------------- batches


def test_requests_are_stored_and_replay_changes_nothing(manager, token, db):  # noqa: F811
    first = send(
        manager, token, req(1), req(2, status="pending", reward={"amount": 125000, "unit": "BON"})
    )
    assert first.status_code == 200, first.text
    assert first.json() == {
        "contract": "1.4",
        "accepted": 2,
        "created": 2,
        "updated": 0,
        "unchanged": 0,
    }
    one, two = rows(db)
    assert (one.status, one.match_status, one.opened_at is not None) == ("open", "pending", True)
    assert (two.status, two.reward_amount, two.reward_unit, two.opened_at) == (
        "pending",
        Decimal("125000.00"),
        "BON",
        None,
    )
    assert one.external_ids == {"tmdb": {"media_type": "movie", "id": 550}}

    db.execute(update(TrackerRequest).values(match_status="matched", match_reason="matched"))
    db.commit()
    again = send(
        manager, token, req(1), req(2, status="pending", reward={"amount": 125000, "unit": "BON"})
    )
    assert again.json()["unchanged"] == 2
    assert {r.match_status for r in rows(db)} == {"matched"}


def test_a_changed_request_is_matched_again_and_undismissed(manager, token, db):  # noqa: F811
    send(manager, token, req(1))
    db.execute(
        update(TrackerRequest).values(
            match_status="dismissed", match_reason="dismissed", dismissed_at=REQUESTED
        )
    )
    db.commit()
    r = send(manager, token, req(1, reward={"amount": 10.5, "unit": "BON"}))
    assert r.json()["updated"] == 1
    (row,) = rows(db)
    assert (row.match_status, row.dismissed_at, row.reward_amount) == (
        "pending",
        None,
        Decimal("10.50"),
    )


def test_opened_at_moves_only_when_a_request_becomes_open(manager, token, db):  # noqa: F811
    send(manager, token, req(1, status="filled"))
    assert rows(db)[0].opened_at is None
    send(manager, token, req(1, status="open"))
    reopened = rows(db)[0].opened_at
    assert reopened is not None
    send(manager, token, req(1, status="open", claimed_on_tracker=True))
    assert rows(db)[0].opened_at == reopened


def test_request_batches_need_contract_1_4(manager, token):  # noqa: F811
    r = send(manager, token, req(1), contract="1.3")
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "unsupported_contract"
    assert r.json()["detail"]["supported"] == ["1.4", "1.5"]


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"name": "  "}, "name"),
        ({"status": "closed"}, "status"),
        ({"requested_at": "2026-12-01T20:00:00"}, "requested_at"),
        ({"url": "ftp://x"}, "url"),
        ({"reward": {"amount": "1,000", "unit": "BON"}}, "reward.amount"),
        ({"reward": {"amount": -1, "unit": "BON"}}, "reward.amount"),
        ({"reward": {"amount": 1, "unit": ""}}, "reward.unit"),
        ({"claimed_on_tracker": "yes"}, "claimed_on_tracker"),
        ({"source_item_id": ""}, "source_item_id"),
    ],
)
def test_invalid_requests_are_refused_whole(manager, token, db, over, field):  # noqa: F811
    r = send(manager, token, req(1), req(2, **over))
    assert r.status_code == 422, r.text
    errors = r.json()["detail"]["errors"]
    assert {"index": 1, "field": field} == {k: errors[0][k] for k in ("index", "field")}
    assert rows(db) == []


def test_duplicate_ids_in_one_batch(manager, token):  # noqa: F811
    r = send(manager, token, req(1), req(1))
    assert r.json()["detail"]["errors"][0]["message"] == "duplicates request 0 in this batch"


def test_requests_leave_the_checkpoint_and_sightings_alone(manager, token, db):  # noqa: F811
    post(manager, token, {"contract": "1.4", "checkpoint": "c1", "sightings": [item(1)]})
    send(manager, token, req(1))
    assert call(manager, token, "GET", "source").json()["checkpoint"] == "c1"


def test_disabled_source_cannot_send_requests(manager, token, db):  # noqa: F811
    source_id = manager.get("/api/sources").json()[0]["id"]
    manager.patch(f"/api/sources/{source_id}", json={"enabled": False})
    assert send(manager, token, req(1)).status_code == 403


# ---------------------------------------------------------------- listing and withdrawing


def fill(client, tok, n: int) -> None:
    r = send(client, tok, *[req(i) for i in range(n)])
    assert r.json()["created"] == n, r.text


def withdraw(client, tok, ids, **over):
    return call(
        client,
        tok,
        "POST",
        "request-withdrawals",
        {"contract": "1.4", "source_item_ids": ids, **over},
    )


def test_request_items_page_and_skip_withdrawn(manager, token):  # noqa: F811
    fill(manager, token, 5)
    assert withdraw(manager, token, ["req-1"]).json() == {
        "contract": "1.4",
        "withdrawn": 1,
        "unknown": 0,
        "already_withdrawn": 0,
    }
    seen, cursor = [], None
    while True:
        page = call(
            manager,
            token,
            "GET",
            "request-items",
            limit=2,
            **({"cursor": cursor} if cursor else {}),
        )
        body = page.json()
        seen += body["source_item_ids"]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == ["req-0", "req-2", "req-3", "req-4"]


def test_request_withdrawal_replay_and_restore(manager, token, db):  # noqa: F811
    fill(manager, token, 3)
    withdraw(manager, token, ["req-0"])
    again = withdraw(manager, token, ["req-0", "nope"]).json()
    assert (again["withdrawn"], again["already_withdrawn"], again["unknown"]) == (0, 1, 1)
    r = send(manager, token, req(0))
    assert r.json()["updated"] == 1
    assert all(row.withdrawn_at is None for row in rows(db))


def test_small_request_lists_skip_the_mass_withdrawal_guard(manager, token):  # noqa: F811
    fill(manager, token, 9)
    # 5 of 9 is over 30%, but 9 live requests is under the guard's minimum of 20.
    assert withdraw(manager, token, [f"req-{i}" for i in range(5)]).status_code == 200


def test_large_request_lists_keep_the_guard(manager, token):  # noqa: F811
    fill(manager, token, 20)
    refused = withdraw(manager, token, [f"req-{i}" for i in range(6)])
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "mass_withdrawal"
    assert withdraw(manager, token, [f"req-{i}" for i in range(5)]).status_code == 200
    assert (
        withdraw(manager, token, [f"req-{i}" for i in range(5, 11)], force=True).status_code == 200
    )


def test_request_withdrawals_need_contract_1_4(manager, token):  # noqa: F811
    fill(manager, token, 1)
    r = call(
        manager,
        token,
        "POST",
        "request-withdrawals",
        {"contract": "1.3", "source_item_ids": ["req-0"]},
    )
    assert r.status_code == 422 and r.json()["detail"]["supported"] == ["1.4", "1.5"]


def test_sighting_withdrawals_ignore_requests(manager, token):  # noqa: F811
    fill(manager, token, 2)
    r = call(
        manager, token, "POST", "withdrawals", {"contract": "1.4", "source_item_ids": ["req-0"]}
    )
    assert r.json()["unknown"] == 1
    other = create_source(manager, name="other")["token"]
    assert withdraw(manager, other, ["req-0"]).json()["unknown"] == 1
