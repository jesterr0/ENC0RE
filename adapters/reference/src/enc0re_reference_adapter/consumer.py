"""Completion consumer: append each event to a JSON Lines file.

Enable it with ENC0RE_CONSUMERS=reference-jsonl and set
ENC0RE_REFERENCE_EVENTS_FILE. Delivery is at least once, so the consumer
skips an event_id it already wrote.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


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
    path = _path()
    if event["event_id"] in delivered_ids(path):
        return
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, sort_keys=True) + "\n")
