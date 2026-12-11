"""The adapter test kit (adapters/testkit) must apply the core's rules (4.4).

The kit carries its own standard-library copy of the release source and
registration rules, so adapter authors need not install the core. These tests
run the same inputs through both and fail when they disagree.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from enc0re import extensions, ingest, logs
from enc0re.event_types import EVENT_TYPES
from enc0re.version import CONTRACTS

KIT = Path(__file__).resolve().parents[2] / "adapters" / "testkit" / "src"
sys.path.insert(0, str(KIT))
from enc0re_testkit import contract as kit  # noqa: E402
from enc0re_testkit import registration as kit_reg  # noqa: E402

from tests.test_extensions import reg  # noqa: E402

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


def core_outcome(payload):
    try:
        _, items = ingest.parse_batch(payload)
    except ingest.IngestError as exc:
        return exc.code, _fields(exc.detail().get("errors", []))
    rows = [ingest._row(0, i) for i in items]
    return "ok", [{k: v for k, v in r.items() if k != "source_id"} for r in rows]


def kit_outcome(payload):
    try:
        _, items = kit.check_batch(payload)
    except kit.ContractError as exc:
        return exc.code, _fields(exc.detail().get("errors", []))
    return "ok", items


def _fields(errors):
    # The kit names the field; the core sometimes adds a list index below it.
    return {(e["index"], ".".join(e["field"].split(".")[:2])) for e in errors}


@pytest.mark.parametrize("payload", VALID)
def test_kit_accepts_what_the_core_accepts(payload):
    core, kit_ = core_outcome(payload), kit_outcome(payload)
    assert core[0] == "ok", core
    assert kit_ == core


@pytest.mark.parametrize("payload", INVALID)
def test_kit_refuses_what_the_core_refuses(payload):
    core, kit_ = core_outcome(payload), kit_outcome(payload)
    assert core[0] != "ok"
    assert kit_ == core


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


def _withdrawal_outcome(check, error, payload):
    try:
        result = check(payload)
    except error as exc:
        return exc.code, _fields(exc.detail().get("errors", [])), exc.detail().get("supported")
    return "ok", result


@pytest.mark.parametrize("payload", WITHDRAWALS)
def test_kit_checks_withdrawals_like_the_core(payload):
    core = _withdrawal_outcome(ingest.parse_withdrawal, ingest.IngestError, payload)
    if core[0] == "ok":
        body = core[1]
        core = ("ok", (list(dict.fromkeys(body.source_item_ids)), body.force))
    assert _withdrawal_outcome(kit.check_withdrawal, kit.ContractError, payload) == core


@pytest.mark.parametrize("payload", WITHDRAWALS)
def test_kit_checks_request_withdrawals_like_the_core(payload):

    def core_check(p):
        return ingest.parse_withdrawal(p, ingest.REQUEST_CONTRACTS)

    core = _withdrawal_outcome(core_check, ingest.IngestError, payload)
    if core[0] == "ok":
        body = core[1]
        core = ("ok", (list(dict.fromkeys(body.source_item_ids)), body.force))

    def kit_check(p):
        return kit.check_withdrawal(p, requests=True)

    assert _withdrawal_outcome(kit_check, kit.ContractError, payload) == core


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


def core_request_outcome(payload):
    try:
        _, items = ingest.parse_requests(payload)
    except ingest.IngestError as exc:
        return exc.code, _fields(exc.detail().get("errors", []))
    rows = [ingest._request_row(0, i) for i in items]
    return "ok", [{k: v for k, v in r.items() if k != "source_id"} for r in rows]


def kit_request_outcome(payload):
    from decimal import Decimal

    try:
        items = kit.check_request_batch(payload)
    except kit.ContractError as exc:
        return exc.code, _fields(exc.detail().get("errors", []))
    out = []
    for i in items:
        row = {k: v for k, v in i.items() if k != "reward"}
        reward = i["reward"]
        row["reward_amount"] = round(Decimal(str(reward["amount"])), 2) if reward else None
        row["reward_unit"] = reward["unit"] if reward else None
        out.append(row)
    return "ok", out


@pytest.mark.parametrize("payload", REQUESTS_VALID)
def test_kit_accepts_requests_the_core_accepts(payload):
    core, kit_ = core_request_outcome(payload), kit_request_outcome(payload)
    assert core[0] == "ok", core
    assert kit_ == core


@pytest.mark.parametrize("payload", REQUESTS_INVALID)
def test_kit_refuses_requests_the_core_refuses(payload):
    core, kit_ = core_request_outcome(payload), kit_request_outcome(payload)
    assert core[0] != "ok"
    assert kit_ == core


def test_limits_and_versions_agree():
    assert kit.SUPPORTED_CONTRACTS == ingest.SUPPORTED_CONTRACTS
    assert kit.WITHDRAWAL_CONTRACTS == ingest.WITHDRAWAL_CONTRACTS
    assert kit.MAX_ITEMS_PAGE == ingest.MAX_ITEMS_PAGE
    assert kit.MASS_WITHDRAWAL == ingest.MASS_WITHDRAWAL
    assert kit.REQUEST_CONTRACTS == ingest.REQUEST_CONTRACTS
    assert kit.MASS_WITHDRAWAL_MIN_REQUESTS == ingest.MASS_WITHDRAWAL_MIN_REQUESTS
    assert kit.MAX_REWARD == ingest.MAX_REWARD
    assert list(kit.SUPPORTED_CONTRACTS) == CONTRACTS["release_source"]
    assert kit.MAX_BATCH == ingest.MAX_BATCH
    assert kit.MAX_BODY_BYTES == ingest.MAX_BODY_BYTES
    assert kit.MAX_LOG_ENTRIES == logs.MAX_INGEST_ENTRIES
    assert kit.MAX_LOG_BYTES == logs.MAX_INGEST_BYTES
    assert tuple(logs.INGEST_LEVELS) == kit.LOG_LEVELS
    assert kit.SLUG.pattern == ingest.SLUG.pattern
    assert list(kit_reg.REGISTRATION_CONTRACTS) == CONTRACTS[extensions.REGISTRATION_CONTRACT]
    assert set(kit_reg.CAPABILITY_CONTRACTS) == set(extensions.CAPABILITIES)
    for cap, versions in kit_reg.CAPABILITY_CONTRACTS.items():
        assert list(versions) == CONTRACTS[extensions.CAPABILITIES[cap]]
    assert kit_reg.FIELD_TYPES == extensions.FIELD_TYPES
    assert kit_reg.EVENT_TYPES == EVENT_TYPES
    for name in ("ID_RE", "ENV_RE", "VERSION_RE", "TARGET_RE"):
        assert getattr(kit_reg, name).pattern == getattr(extensions, name).pattern


SAMPLE_VALUES = {"string": "x", "int": "1", "bool": "true", "path": "/x", "url": "http://x"}

REGISTRATIONS = [
    ("x", reg()),
    ("x", lambda: reg()),
    ("x", reg(capabilities={"release_source": {"contract": "1.0"}}, config=[])),
    ("x", reg(capabilities={"release_source": {"contract": "1.7"}})),
    ("x", reg(capabilities={"release_source": {"contract": "2.0"}})),
    ("x", reg(name="")),
    ("x", reg(config={"A": "string"})),
    ("x", reg(config=[{"name": "A", "secret": "yes"}])),
    ("x", reg(config=["A"])),
    ("x", reg(capabilities={"completion_consumer": {"contract": "1.0", "deliver": "nope:f"}})),
    ("Bad ID", reg()),
    ("x", reg(id="y")),
    ("x", reg(contract="2.0")),
    ("x", reg(contract="1.1")),
    ("x", reg(capabilities={})),
    ("x", reg(capabilities={"teleport": {"contract": "1.0"}})),
    ("x", reg(capabilities={"completion_consumer": {"contract": "1.0"}})),
    ("x", reg(capabilities={"release_source": {"contract": "one"}})),
    ("x", reg(config=[{"name": "lower", "type": "string"}])),
    ("x", reg(config=[{"name": "A_B", "type": "float"}])),
    ("x", reg(config=[{"name": "A"}, {"name": "A"}])),
    ("x", ["not", "a", "dict"]),
    (
        "x",
        reg(
            capabilities={
                "completion_consumer": {
                    "contract": "1.0",
                    "deliver": "json:dumps",
                    "events": ["claim.created"],
                }
            }
        ),
    ),
    (
        "x",
        reg(
            capabilities={
                "completion_consumer": {
                    "contract": "1.0",
                    "deliver": "json:dumps",
                    "events": ["claim.created"],
                }
            }
        ),
    ),
    (
        "x",
        reg(
            capabilities={
                "completion_consumer": {
                    "contract": "1.0",
                    "deliver": "json:dumps",
                    "events": ["claim.completed"],
                }
            }
        ),
    ),
    (
        "x",
        reg(
            capabilities={
                "completion_consumer": {
                    "contract": "1.0",
                    "deliver": "json:dumps",
                    "events": ["nope"],
                }
            }
        ),
    ),
    (
        "x",
        reg(
            capabilities={
                "completion_consumer": {"contract": "1.0", "deliver": "json:dumps", "events": []}
            }
        ),
    ),
    ("x", reg(capabilities={"release_source": {"contract": "1.0", "events": ["claim.created"]}})),
]


@pytest.mark.parametrize(("ext_id", "registration"), REGISTRATIONS)
def test_registration_check_agrees(ext_id, registration):
    """The kit passes a registration exactly when the core would load it (settings aside)."""
    try:
        ext = extensions.parse_registration(ext_id, registration, None)
    except extensions.RegistrationError:
        core_ok = False
    else:
        env = {f.name: SAMPLE_VALUES[f.type] for f in ext.config}
        core_ok = extensions.check_extension(ext, env).ok
    assert (kit_reg.check_registration(ext_id, registration) == []) == core_ok
