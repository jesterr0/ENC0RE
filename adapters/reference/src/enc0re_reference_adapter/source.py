"""Release source: synthetic tracker feed -> HTTP sightings.

The feed is what a tracker might return, not the contract shape:

    {"torrents": [{"id": 101, "name": "Show.S01.2160p.WEB-DL-GRP",
                   "uploaded_at": "2026-12-01T20:00:00+00:00",
                   "tmdb": {"type": "tv", "id": 1399}, "imdb": "tt0944947",
                   "link": "https://tracker.example/t/101",
                   "season_pack": true}]}

Items are processed in feed order. The checkpoint is the id of the last item
the core accepted; it is sent with each batch, so it only moves once the batch
is stored. A restart resumes after it. `--replay` sends everything again
(safe: the core ignores unchanged items).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from enc0re_reference_adapter import CONTRACT


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A source credential belongs to the configured core endpoint."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class CoreError(Exception):
    def __init__(self, status: int, body: Any):
        detail = body.get("detail") if isinstance(body, dict) else None
        code = detail.get("code") if isinstance(detail, dict) else None
        super().__init__(f"core answered {status}: {code or detail or body}")
        self.status = status
        self.code = code
        self.body = body


@dataclass
class Core:
    """Minimal HTTP client for the ingest API."""

    base_url: str
    token: str
    timeout: float = 30.0

    def _call(
        self, method: str, path: str, body: Any = None, *, prefix: str = "/api/ingest/v1"
    ) -> Any:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            self.base_url.rstrip("/") + prefix + path,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            opener = urllib.request.build_opener(NoRedirect())
            with opener.open(req, timeout=self.timeout) as res:
                return json.load(res)
        except urllib.error.HTTPError as exc:
            try:
                payload = json.load(exc)
            except ValueError:
                payload = None
            raise CoreError(exc.code, payload) from None

    def source(self) -> dict:
        return self._call("GET", "/source")

    def submit(self, sightings: list[dict], checkpoint: str | None) -> dict:
        body: dict[str, Any] = {"contract": CONTRACT, "sightings": sightings}
        if checkpoint is not None:
            body["checkpoint"] = checkpoint
        return self._call("POST", "/sightings", body)


def to_sighting(item: dict) -> dict:
    """Map one tracker item onto the contract."""
    ids: dict[str, Any] = {}
    if tmdb := item.get("tmdb"):
        ids["tmdb"] = {"media_type": tmdb["type"], "id": int(tmdb["id"])}
    if imdb := item.get("imdb"):
        ids["imdb"] = imdb
    sighting: dict[str, Any] = {
        "source_item_id": str(item["id"]),
        "raw_name": item["name"],
        "published_at": item["uploaded_at"],
        "external_ids": ids,
    }
    if link := item.get("link"):
        sighting["url"] = link
    # The tracker knows better than the name parser whether this is a pack.
    evidence: dict[str, Any] = {}
    if item.get("season_pack") is True and item.get("season") is not None:
        evidence.update(scope="season", season=int(item["season"]))
    if extra := item.get("evidence"):
        evidence.update(extra)
    if evidence:
        sighting["evidence"] = evidence
    return sighting


def batches(items: list[dict], size: int) -> Iterable[list[dict]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


@dataclass
class RunResult:
    batches: int = 0
    accepted: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    checkpoint: str | None = None


def run(core: Core, feed: dict, *, batch_size: int = 100, replay: bool = False) -> RunResult:
    items = list(feed.get("torrents", []))
    result = RunResult()
    checkpoint = None if replay else core.source().get("checkpoint")
    if checkpoint is not None:
        ids = [str(i["id"]) for i in items]
        # Resume after the last accepted item; an unknown checkpoint means start over.
        items = items[ids.index(checkpoint) + 1 :] if checkpoint in ids else items
    for chunk in batches(items, batch_size):
        answer = core.submit([to_sighting(i) for i in chunk], checkpoint=str(chunk[-1]["id"]))
        result.batches += 1
        for key in ("accepted", "created", "updated", "unchanged"):
            setattr(result, key, getattr(result, key) + answer[key])
        result.checkpoint = answer["checkpoint"]
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="enc0re-reference-adapter")
    parser.add_argument("feed", help="path to the synthetic tracker feed (JSON)")
    parser.add_argument("--url", default=os.environ.get("ENC0RE_URL", "http://localhost:8080"))
    parser.add_argument("--batch-size", type=int, default=100)
    parser.add_argument("--replay", action="store_true", help="ignore the checkpoint")
    args = parser.parse_args(argv)
    token = os.environ.get("ENC0RE_SOURCE_TOKEN")
    if not token:
        print("set ENC0RE_SOURCE_TOKEN to the source's token", file=sys.stderr)
        return 2
    with open(args.feed, encoding="utf-8") as fh:
        feed = json.load(fh)
    try:
        result = run(Core(args.url, token), feed, batch_size=args.batch_size, replay=args.replay)
    except CoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        f"{result.batches} batches: {result.created} new, {result.updated} updated, "
        f"{result.unchanged} unchanged; checkpoint {result.checkpoint}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
