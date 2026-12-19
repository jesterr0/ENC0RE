# Run from the repo root:
#   uv run --project backend python core/tests/fixtures/make_ingest_golden.py core/tests/fixtures/ingest_golden.json
"""The Python core's answers to release-source payloads: the stored rows for
valid ones, the error detail for invalid ones."""
import copy, json, pathlib, sys

from enc0re.ingest import (IngestError, _json_default, _request_row, _row, parse_batch,
                           parse_requests, parse_withdrawal)

OK = {"source_item_id": "a1", "raw_name": "Movie.2020.1080p.BluRay-GRP", "published_at": "2026-01-02T03:04:05Z"}
REQ = {"source_item_id": "r1", "name": "Movie 2020 1080p", "requested_at": "2026-01-02T03:04:05+02:00"}

def with_(base, **kw):
    out = copy.deepcopy(base)
    for k, v in kw.items():
        if v is DROP:
            out.pop(k, None)
        else:
            out[k] = v
    return out

DROP = object()
sightings = [
    OK,
    with_(OK, raw_name="  padded name  ", url="https://t.example/x?id=1", checkpoint_ignored=1),
    with_(OK, published_at="2026-01-02T03:04:05.123456+05:30"),
    with_(OK, published_at="2026-01-02 03:04:05+00:00"),
    with_(OK, published_at="2026-01-02T03:04:05.1Z"),
    with_(OK, published_at="2026-01-02T03:04Z"),
    with_(OK, external_ids={"tmdb": {"media_type": "tv", "id": 5, "x": 1}, "imdb": "tt0123", "tvdb": 7, "other": "y"}),
    with_(OK, external_ids={"tmdb": None, "imdb": None}),
    with_(OK, evidence={"group": "GRP", "scope": "season", "season": 2, "episode": 3,
                        "resolution": " 2160P ", "dynamic_range": ["DV", "hdr10"], "cut": "extended",
                        "extra": ["imax"], "attributes": {"Audio": "Atmos", "src": ["web", "bluray"]}, "unknown": 1}),
    with_(OK, evidence={"season": 0, "episode": 0, "attributes": {}}),
    with_(OK, evidence={"group": None, "resolution": None}),
    # invalid
    with_(OK, source_item_id=""), with_(OK, source_item_id=5), with_(OK, source_item_id="x" * 256),
    with_(OK, source_item_id=DROP), with_(OK, raw_name=DROP), with_(OK, raw_name="   "), with_(OK, raw_name=""),
    with_(OK, raw_name="x" * 513), with_(OK, raw_name=3),
    with_(OK, published_at=DROP), with_(OK, published_at=1700000000), with_(OK, published_at="2026-01-02T03:04:05"),
    with_(OK, published_at="yesterday"), with_(OK, published_at="2026-13-02T03:04:05Z"), with_(OK, published_at="2026-01-02"),
    with_(OK, published_at=""), with_(OK, published_at="2026-01-32T00:00:00Z"), with_(OK, published_at="2026-01-02T25:00:00Z"),
    with_(OK, published_at="2026/01/02T03:04:05Z"), with_(OK, published_at=None),
    with_(OK, url="ftp://x"), with_(OK, url="https://has space"), with_(OK, url="http://" + "x" * 2050), with_(OK, url=5),
    with_(OK, external_ids="tt1"), with_(OK, external_ids={"tmdb": {"media_type": "person", "id": 5}}),
    with_(OK, external_ids={"tmdb": {"media_type": "movie", "id": 0}}),
    with_(OK, external_ids={"tmdb": {"media_type": "movie", "id": "5"}}),
    with_(OK, external_ids={"tmdb": {"media_type": "movie", "id": 5.0}}),
    with_(OK, external_ids={"tmdb": {"media_type": "movie", "id": True}}),
    with_(OK, external_ids={"tmdb": {"id": 5}}), with_(OK, external_ids={"tmdb": 5}),
    with_(OK, external_ids={"imdb": "nm123"}), with_(OK, external_ids={"imdb": 123}),
    with_(OK, external_ids={"tvdb": -1}), with_(OK, external_ids={"tvdb": "1"}),
    with_(OK, evidence=[]), with_(OK, evidence={"group": ""}), with_(OK, evidence={"group": "g" * 65}),
    with_(OK, evidence={"group": 5}), with_(OK, evidence={"scope": "film"}),
    with_(OK, evidence={"season": -1}), with_(OK, evidence={"season": 10000}), with_(OK, evidence={"season": "1"}),
    with_(OK, evidence={"season": 1.0}), with_(OK, evidence={"episode": 100000}), with_(OK, evidence={"episode": False}),
    with_(OK, evidence={"resolution": "BAD SLUG"}), with_(OK, evidence={"resolution": 1080}),
    with_(OK, evidence={"resolution": []}), with_(OK, evidence={"resolution": ["a"] * 9}),
    with_(OK, evidence={"resolution": ["ok", "NOT OK!"]}), with_(OK, evidence={"resolution": ["ok", 5]}),
    with_(OK, evidence={"resolution": "x" * 33}), with_(OK, evidence={"dynamic_range": {"a": 1}}),
    with_(OK, evidence={"attributes": {"BAD KEY": "x"}}), with_(OK, evidence={"attributes": {"k": "BAD VAL"}}),
    with_(OK, evidence={"attributes": {f"k{i}": "v" for i in range(17)}}), with_(OK, evidence={"attributes": []}),
    with_(OK, evidence={"attributes": {"k": None}}),
    with_(OK, source_item_id="", raw_name="", published_at="x", url="y", evidence={"season": -1, "group": ""}),
    5, "text", None, [], {},
]

batches = [{"contract": "1.0", "sightings": [s]} for s in sightings]
batches += [
    {"contract": "1.0", "checkpoint": "cp-1", "sightings": [OK, with_(OK, source_item_id="a2")]},
    {"contract": "1.0", "sightings": [OK, OK, with_(OK, source_item_id="")]},
    {"contract": "1.0", "sightings": []}, {"contract": "1.0", "sightings": [OK] * 501},
    {"contract": "1.0", "sightings": "x"}, {"contract": "1.0"}, {"contract": "1.0", "checkpoint": "c" * 1025, "sightings": [OK]},
    {"contract": "1.0", "checkpoint": 5, "sightings": [OK]}, {"contract": "2.0", "sightings": [OK]}, {"sightings": [OK]},
    {"contract": 1.0, "sightings": [OK]}, [], "x", None,
]
withdrawals = [
    {"contract": "1.0", "source_item_ids": ["a", "b", "a"]}, {"contract": "1.0", "source_item_ids": ["a"], "force": True, "x": 1},
    {"contract": "1.0", "source_item_ids": []}, {"contract": "1.0", "source_item_ids": ["a"] * 501},
    {"contract": "1.0", "source_item_ids": [""]}, {"contract": "1.0", "source_item_ids": [5, "x" * 256]},
    {"contract": "1.0", "source_item_ids": "a"}, {"contract": "1.0"}, {"contract": "1.0", "source_item_ids": ["a"], "force": "yes"},
    {"contract": "1.0", "source_item_ids": ["a"], "force": 1}, {"contract": "3.0", "source_item_ids": ["a"]}, {}, 7,
]
requests = [
    REQ,
    with_(REQ, status="pending", claimed_on_tracker=True, url="http://t/1", reward={"amount": 2.675, "unit": " BP "}),
    with_(REQ, reward={"amount": 2.665, "unit": "GB"}), with_(REQ, reward={"amount": 10, "unit": "x"}),
    with_(REQ, reward={"amount": 1e16, "unit": "x"}), with_(REQ, reward={"amount": 0.005, "unit": "x"}),
    with_(REQ, reward={"amount": 0.015, "unit": "x"}), with_(REQ, reward={"amount": 123456.789, "unit": "x"}),
    with_(REQ, reward=None, claimed_on_tracker=None, status="filled"),
    with_(REQ, evidence={"resolution": "1080p", "scope": "movie"}, external_ids={"tmdb": {"media_type": "movie", "id": 9}}),
    with_(REQ, name="  "), with_(REQ, name=DROP), with_(REQ, requested_at="2026-01-02"), with_(REQ, status="closed"),
    with_(REQ, claimed_on_tracker="yes"), with_(REQ, claimed_on_tracker=1), with_(REQ, reward={"amount": "1,000", "unit": "x"}),
    with_(REQ, reward={"amount": True, "unit": "x"}), with_(REQ, reward={"amount": -1, "unit": "x"}),
    with_(REQ, reward={"amount": 1e17, "unit": "x"}), with_(REQ, reward={"amount": 1, "unit": "  "}),
    with_(REQ, reward={"amount": 1, "unit": "u" * 17}), with_(REQ, reward={"amount": 1}), with_(REQ, reward=5),
    with_(REQ, url="mailto:x"), 3,
]
request_batches = [{"contract": "1.0", "requests": [r]} for r in requests]
request_batches += [
    {"contract": "1.0", "requests": [REQ, REQ]}, {"contract": "1.0", "requests": []}, {"contract": "1.0"},
    {"contract": "9", "requests": [REQ]}, None,
]

def run(fn, payload, rows):
    try:
        batch, items = fn(payload) if rows else (fn(payload), None)
    except IngestError as e:
        return {"status": e.status, "detail": e.detail()}
    if rows is None:
        return {"ok": batch.model_dump(mode="json")}
    return {"ok": json.loads(json.dumps([rows(1, i) for i in items], default=_json_default)),
            "checkpoint": getattr(batch, "checkpoint", None)}

cases = [{"kind": "sightings", "payload": p, "result": run(parse_batch, p, _row)} for p in batches]
cases += [{"kind": "withdrawal", "payload": p, "result": run(parse_withdrawal, p, None)} for p in withdrawals]
cases += [{"kind": "requests", "payload": p, "result": run(parse_requests, p, _request_row)} for p in request_batches]
pathlib.Path(sys.argv[1]).write_text(json.dumps(cases, indent=0, ensure_ascii=False) + "\n")
print(len(cases), "cases")
