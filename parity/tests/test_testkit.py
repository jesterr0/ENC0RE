"""The adapter test kit (adapters/testkit) applies the core's rules.

The kit carries its own standard-library copy of the release source rules, so
adapter authors need not install the core. Each payload goes through the
kit's check and the core's ingest API; their verdicts must agree: both accept
(and the core stores what the kit returns), or both refuse with the same code
and the same fields."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from enc0re_testkit import contract as kit

from conftest import ANON
from test_ingest import auth, make_source

T = "2026-12-01T20:00:00+00:00"


def item(n=1, **over) -> dict:
    base = {"source_item_id": f"i{n}", "raw_name": f"Show.S01-GRP{n}", "published_at": T}
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def ev(**evidence) -> dict:
    return item(evidence=evidence)


def ids(**external) -> dict:
    return item(external_ids=external)


def batch(*items, **over) -> dict:
    return {"contract": "1.0", "sightings": list(items), **over}


VALID = [
    batch(item()),
    batch(item(published_at="2026-12-01T20:00:00Z")),
    batch(item(published_at="2026-12-01 21:00:00.123456+01:00")),
    batch(item(raw_name="  Padded.Name-GRP  ", url="https://t.example/1", future=1), extra=True),
    batch(ids(tmdb={"media_type": "tv", "id": 1399}, imdb="tt0944947", tvdb=121361)),
    batch(ids(tmdb=None, imdb=None), item(2, url=None, evidence={"group": None})),
    batch(ev(group="GRP", scope="season", season=0, episode=99999)),
    batch(ev(resolution="2160P", dynamic_range=["DV", " hdr "], cut="extended")),
    batch(ev(attributes={"Lang": ["EN", "fr"], "source": "webdl"})),
    batch(item(), checkpoint="x" * 1024),
    batch(*[item(i) for i in range(500)]),
    # Every limit, exactly at the edge.
    batch(item(source_item_id="x" * 255, raw_name="y" * 512)),
    batch(item(url="https://t.example/" + "x" * 2030)),
    batch(ids(imdb="tt" + "9" * 10, tvdb=1, tmdb={"media_type": "movie", "id": 1})),
    batch(ev(group="x" * 64, season=9999, episode=0)),
    batch(ev(resolution=["a"] * 8, cut="c" * 32)),
    batch(ev(attributes={f"k{i}": "v" for i in range(16)})),
]

INVALID = [
    batch(item(published_at="2026-12-01T20:00:00")),
    batch(item(published_at=1764619200)),
    batch(item(published_at="yesterday")),
    batch(item(raw_name="   ")),
    batch(item(raw_name="x" * 513)),
    batch(item(raw_name=...)),
    batch(item(source_item_id="")),
    batch(item(source_item_id="x" * 256)),
    batch(item(source_item_id=7)),
    batch(item(url="javascript:alert(1)")),
    batch(item(url="https://t.example/" + "x" * 2040)),
    batch(item(external_ids=None)),
    batch(item(evidence=["group"])),
    batch(ids(tmdb={"id": 5})),
    batch(ids(tmdb={"media_type": "tv", "id": "5"})),
    batch(ids(tmdb={"media_type": "tv", "id": 0})),
    batch(ids(tmdb={"media_type": "tv", "id": True})),
    batch(ids(tmdb=[1])),
    batch(ids(imdb="123")),
    batch(ids(tvdb=-1)),
    batch(ev(group="")),
    batch(ev(group="x" * 65)),
    batch(ev(scope="pack")),
    batch(ev(season=-1)),
    batch(ev(season=10000)),
    batch(ev(season=1.0)),
    batch(ev(episode=True)),
    batch(ev(resolution="Not A Slug!")),
    batch(ev(resolution=[])),
    batch(ev(resolution=["a"] * 9)),
    batch(ev(cut=["ok", "No!"])),
    batch(ev(dynamic_range="x" * 33)),
    batch(ev(attributes={f"k{i}": "v" for i in range(17)})),
    batch(ev(attributes={"Bad Key": "x"})),
    batch(ev(attributes={"lang": ["en", "No!"]})),
    batch("not an object"),
    batch(item(1), item(1)),
    batch(item(1), item(2, raw_name=" "), item(3, url="ftp://x"), item(3)),
    batch(),
    batch(*[item(i) for i in range(501)]),
    {"contract": "1.0", "sightings": "x"},
    {"contract": "1.0"},
    batch(item(), checkpoint="x" * 1025),
    batch(item(), checkpoint=5),
    batch(item(), contract="2.0"),
    batch(item(), contract=1.0),
    {"sightings": [item()]},
    [batch(item())],
]



SIGHTING_COLUMNS = "source_item_id, raw_name, published_at, url, external_ids, evidence"
REQUEST_COLUMNS = ("source_item_id, name, url, requested_at, status, claimed_on_tracker,"
                   " reward_amount, reward_unit, evidence, external_ids")


def _fields(errors):
    # The kit names the field; the core sometimes adds a list index below it.
    return {(e["index"], ".".join(e["field"].split(".")[:2])) for e in errors}


def core_post(client, path, payload):
    """(code, fields, supported) of a refusal, or ("ok",)."""
    r = client.post(f"/api/ingest/v1/{path}", content=json.dumps(payload),
                    headers={**auth(), **ANON, "Content-Type": "application/json"})
    if r.status_code == 200:
        return ("ok",)
    detail = r.json()["detail"]
    assert isinstance(detail, dict), r.text
    return detail["code"], _fields(detail.get("errors", [])), detail.get("supported")


def kit_verdict(check, payload):
    try:
        result = check(payload)
    except kit.ContractError as exc:
        return (exc.code, _fields(exc.detail().get("errors", [])), exc.detail().get("supported")), None
    return ("ok",), result


def rows(db, table, columns):
    return [dict(zip([c.strip() for c in columns.split(",")], r))
            for r in db.execute(f"SELECT {columns} FROM {table} ORDER BY id")]


@pytest.fixture
def source(db):
    return make_source(db)


@pytest.mark.parametrize("payload", VALID + INVALID)
def test_sightings(client, db, source, payload):
    verdict, result = kit_verdict(kit.check_batch, payload)
    assert core_post(client, "sightings", payload) == verdict
    assert (verdict == ("ok",)) == (payload in VALID)
    if result is not None:
        assert rows(db, "sighting", SIGHTING_COLUMNS) == result[1]


def withdrawal(ids, **over) -> dict:
    return {"contract": "1.0", "source_item_ids": ids, **over}


WITHDRAWALS = [
    withdrawal(["a"]),
    withdrawal(["a", "a", "x" * 255], force=True, future=1),
    withdrawal([f"i{i}" for i in range(500)], force=False),
    withdrawal([]),
    withdrawal([f"i{i}" for i in range(501)]),
    withdrawal(["a", 7, ""]),
    withdrawal(["x" * 256]),
    withdrawal("a"),
    withdrawal(["a"], force="true"),
    withdrawal(["a"], force=None),
    withdrawal(["a"], force=1),
    withdrawal(["a"], contract="2.0"),
    {"source_item_ids": ["a"]},
    {"contract": "1.0"},
    [],
]



@pytest.mark.parametrize("payload", WITHDRAWALS)
def test_withdrawals(client, source, payload):
    verdict, _ = kit_verdict(kit.check_withdrawal, payload)
    assert core_post(client, "withdrawals", payload) == verdict


@pytest.mark.parametrize("payload", WITHDRAWALS)
def test_request_withdrawals(client, source, payload):
    verdict, _ = kit_verdict(lambda p: kit.check_withdrawal(p, requests=True), payload)
    assert core_post(client, "request-withdrawals", payload) == verdict


def rq(n=1, **over) -> dict:
    base = {"source_item_id": f"r{n}", "name": f"Movie {n} 2010", "requested_at": T}
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def rbatch(*items, contract="1.0") -> dict:
    return {"contract": contract, "requests": list(items)}


REQUESTS_VALID = [
    rbatch(rq()),
    rbatch(rq(status="pending", claimed_on_tracker=True, reward={"amount": 125000, "unit": "BON"})),
    rbatch(rq(reward={"amount": 10.505, "unit": " BON "}, url="https://t.example/r/1")),
    rbatch(
        rq(status="filled", external_ids={"imdb": "tt0137523"}, evidence={"resolution": "2160p"})
    ),
    rbatch(rq(name="  Movie  "), rq(2, future=True)),
    rbatch(*[rq(i) for i in range(500)]),
]
REQUESTS_INVALID = [
    rbatch(rq(name=" ")),
    rbatch(rq(name=...)),
    rbatch(rq(status="closed")),
    rbatch(rq(status=None)),
    rbatch(rq(requested_at="2026-12-01")),
    rbatch(rq(claimed_on_tracker="yes")),
    rbatch(rq(reward={"amount": "1,000", "unit": "BON"})),
    rbatch(rq(reward={"amount": True, "unit": "BON"})),
    rbatch(rq(reward={"amount": -1, "unit": "BON"})),
    rbatch(rq(reward={"amount": 10**17, "unit": "BON"})),
    rbatch(rq(reward={"amount": 1, "unit": "x" * 17})),
    rbatch(rq(reward={"amount": 1})),
    rbatch(rq(reward="lots")),
    rbatch(rq(url="ftp://x")),
    rbatch(rq(external_ids={"imdb": "123"})),
    rbatch(rq(evidence={"resolution": "Bad Slug"})),
    rbatch(rq(1), rq(1)),
    rbatch(),
    rbatch(*[rq(i) for i in range(501)]),
    rbatch(rq(), contract="2.0"),
    {"requests": [rq()]},
    {"contract": "1.0", "requests": "x"},
    [rbatch(rq())],
]



def kit_request_rows(items):
    out = []
    for i in items:
        reward = i["reward"]
        out.append({
            **{k: v for k, v in i.items() if k != "reward"},
            "reward_amount": round(Decimal(str(reward["amount"])), 2) if reward else None,
            "reward_unit": reward["unit"] if reward else None,
        })
    return out


@pytest.mark.parametrize("payload", REQUESTS_VALID + REQUESTS_INVALID)
def test_requests(client, db, source, payload):
    verdict, result = kit_verdict(kit.check_request_batch, payload)
    assert core_post(client, "requests", payload) == verdict
    assert (verdict == ("ok",)) == (payload in REQUESTS_VALID)
    if result is not None:
        got = rows(db, "tracker_request", REQUEST_COLUMNS)
        assert sorted(got, key=lambda r: r["source_item_id"]) == sorted(
            kit_request_rows(result), key=lambda r: r["source_item_id"])


def log(level="error", **over):
    return {"level": level, "at": T, "logger": "tracker", "message": "boom", **over}


LOGS_VALID = [
    {"entries": [log(level) for level in kit.LOG_LEVELS]},
    {"entries": [log(level.upper()) for level in kit.LOG_LEVELS]},
    {"entries": [log(traceback="Traceback ...")] * kit.MAX_LOG_ENTRIES},
    {"entries": [log(logger="x" * 128, traceback=None)]},
]
LOGS_INVALID = [
    {"entries": []},
    {"entries": [log()] * (kit.MAX_LOG_ENTRIES + 1)},
    {"entries": [log("info")]},
    {"entries": [log(at="2026-12-01T20:00:00")]},
    {"entries": [log(logger="")]},
    {"entries": [log(logger="x" * 129)]},
    {"entries": [log(message="")]},
    {"entries": [log(traceback=5)]},
    {"entries": ["x"]},
    {},
]


@pytest.mark.parametrize("payload", LOGS_VALID + LOGS_INVALID)
def test_logs(client, source, payload):
    verdict, _ = kit_verdict(kit.check_log_batch, payload)
    got = core_post(client, "logs", payload)
    assert got[0] == verdict[0]
    assert (verdict == ("ok",)) == (payload in LOGS_VALID)


def test_body_limit(client, source):
    padding = "x" * (kit.MAX_BODY_BYTES - 200)
    fits = batch(item(), padding=padding)
    assert len(json.dumps(fits)) <= kit.MAX_BODY_BYTES
    assert core_post(client, "sightings", fits) == ("ok",)
    over = batch(item(), padding=padding + "x" * 400)
    r = client.post("/api/ingest/v1/sightings", content=json.dumps(over),
                    headers={**auth(), **ANON, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_contracts_and_event_types_agree(client):
    from enc0re_testkit import fake_consumer_core

    body = client.get("/api/version").json()
    assert list(kit.SUPPORTED_CONTRACTS) == body["contracts"]["release_source"]
    assert list(fake_consumer_core.CONTRACTS) == body["contracts"]["completion_consumer"]
