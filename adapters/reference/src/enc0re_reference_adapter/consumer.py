"""Completion consumer: append each event to a JSON Lines file.

Contract 2.0: the consumer is its own process. An admin adds it under
Releases -> Deliveries and gives it the token; it asks the core for its events,
writes each one, and acknowledges it:

    ENC0RE_URL=http://localhost:8417 ENC0RE_CONSUMER_TOKEN=cc_... \\
    ENC0RE_REFERENCE_EVENTS_FILE=./completions.jsonl enc0re-reference-consumer

Delivery is at least once, so `deliver` skips an event_id it already wrote.
An event it cannot write is acknowledged as failed, with the reason, and the
core offers it again later.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from enc0re_reference_adapter.source import Core, CoreError

PAGE = 100


def _path() -> Path:
    value = os.environ.get("ENC0RE_REFERENCE_EVENTS_FILE")
    if not value:
        raise RuntimeError("ENC0RE_REFERENCE_EVENTS_FILE is not set")
    return Path(value)


def delivered_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as fh:
        return {json.loads(line)["event_id"] for line in fh if line.strip()}


def deliver(event: dict) -> None:
    """Handle one event. Raising means it failed; the core offers it again."""
    path = _path()
    if event["event_id"] in delivered_ids(path):
        return
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, sort_keys=True) + "\n")


class ConsumerCore(Core):
    """The consumer API (`/api/consumer/v2`) with the source client's HTTP handling."""

    def _consumer_call(self, method: str, path: str, body: Any = None) -> Any:
        return self._call(method, path, body, prefix="/api/consumer/v2")

    def consumer(self) -> dict:
        return self._consumer_call("GET", "/consumer")

    def events(self, limit: int = PAGE) -> list[dict]:
        return self._consumer_call("GET", f"/events?limit={limit}")["events"]

    def acknowledge(self, delivered: list[str], failed: list[dict]) -> dict:
        return self._consumer_call("POST", "/acks", {"delivered": delivered, "failed": failed})


@dataclass
class PassResult:
    delivered: int = 0
    failed: int = 0


def poll_once(core: ConsumerCore, handle: Callable[[dict], None] = deliver) -> PassResult:
    """Ask for events until none are left; handle and acknowledge each page."""
    result = PassResult()
    retry_later: set[str] = set()
    while True:
        page = [e for e in core.events() if e["event_id"] not in retry_later]
        if not page:
            return result
        delivered, failed = [], []
        for event in page:
            try:
                handle(event)
            except Exception as exc:  # noqa: BLE001 - any failure is reported, not fatal
                failed.append(
                    {"event_id": event["event_id"], "error": f"{type(exc).__name__}: {exc}"}
                )
                retry_later.add(event["event_id"])
            else:
                delivered.append(event["event_id"])
        core.acknowledge(delivered, failed)
        result.delivered += len(delivered)
        result.failed += len(failed)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="enc0re-reference-consumer")
    parser.add_argument("--url", default=os.environ.get("ENC0RE_URL", "http://localhost:8417"))
    parser.add_argument("--interval", type=float, default=30.0, help="seconds between passes")
    parser.add_argument("--once", action="store_true", help="run one pass and exit")
    args = parser.parse_args(argv)
    token = os.environ.get("ENC0RE_CONSUMER_TOKEN")
    if not token:
        print("set ENC0RE_CONSUMER_TOKEN to the consumer's token", file=sys.stderr)
        return 2
    try:
        _path()
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2
    core = ConsumerCore(args.url, token)
    while True:
        try:
            result = poll_once(core)
        except CoreError as exc:
            # A refused token or a paused consumer won't fix itself between passes.
            print(exc, file=sys.stderr)
            if args.once or exc.status in (401, 403):
                return 1
        except OSError as exc:
            print(f"core unreachable: {exc}", file=sys.stderr)
            if args.once:
                return 1
        else:
            if result.delivered or result.failed:
                print(f"{result.delivered} delivered, {result.failed} failed", flush=True)
            if args.once:
                return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    raise SystemExit(main())
