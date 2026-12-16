"""Extension registration rules (docs/reference/contracts/extensions.md), standard library only.

`check_registration(ext_id, registration)` returns the problems the core's
`enc0re check` would report for the registration itself: format, ID,
capabilities, config fields. Whether a given core supports the capability
contract versions is that core's call; this checks them against the versions
this kit knows.
"""

from __future__ import annotations

import re
from importlib.metadata import entry_points
from importlib.util import find_spec
from typing import Any

from enc0re_testkit.contract import SUPPORTED_CONTRACTS

ENTRY_POINT_GROUP = "enc0re.extensions"
REGISTRATION_CONTRACTS = ("1.0",)
CAPABILITY_CONTRACTS = {
    "release_source": SUPPORTED_CONTRACTS,
    "completion_consumer": ("1.0", "1.1", "1.2"),
}
# Event type -> (payload version, consumer contract that introduced it).
EVENT_TYPES = {
    "claim.completed": (1, "1.0"),
    "claim.created": (1, "1.0"),
    "claim.canceled": (1, "1.0"),
    "claim.expired": (1, "1.0"),
    "claim.renewed": (1, "1.0"),
    "tool.released": (1, "1.0"),
    "forum.topic_published": (1, "1.0"),
    "request.opened": (1, "1.0"),
    "ops.error": (1, "1.1"),
    "ops.claim_review": (1, "1.1"),
    "ops.points_report": (1, "1.1"),
    "ops.review_summary": (1, "1.2"),
}
FIELD_TYPES = ("string", "int", "bool", "path", "url")
ID_RE = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)$")
TARGET_RE = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_][\w.]*$")


def supports(required: str, supported: tuple[str, ...]) -> bool:
    """Same major, and a supported minor at least the required one."""
    m = VERSION_RE.match(required)
    if not m:
        return False
    for v in supported:
        s = VERSION_RE.match(v)
        if s and s[1] == m[1] and int(s[2]) >= int(m[2]):
            return True
    return False


def _text(obj: dict, key: str, default: str | None = None) -> str | None:
    value = obj.get(key, default)
    return value if isinstance(value, str) and value.strip() else None


def _field_problems(raw: Any) -> list[str]:
    if not isinstance(raw, dict):
        return ["each config field must be an object"]
    name = _text(raw, "name")
    if name is None:
        return ["a config field needs a non-empty 'name'"]
    problems = []
    if not ENV_RE.match(name):
        problems.append(f"config field {name!r} must be an environment variable name")
    if raw.get("type", "string") not in FIELD_TYPES:
        problems.append(f"config field {name!r}: type must be one of {', '.join(FIELD_TYPES)}")
    for flag in ("secret", "required"):
        if not isinstance(raw.get(flag, False), bool):
            problems.append(f"config field {name!r}: {flag!r} must be true or false")
    return problems


def _version(value: str) -> tuple[int, int] | None:
    m = VERSION_RE.match(value)
    return (int(m[1]), int(m[2])) if m else None


def _events_problems(cap: dict, version: str | None) -> list[str]:
    """Problems with a completion consumer's optional `events` list."""
    raw = cap.get("events")
    if raw is None:
        return []
    if not isinstance(raw, list) or not raw or not all(isinstance(e, str) for e in raw):
        return ["completion_consumer 'events' must be a non-empty list of strings"]
    problems = []
    if len(set(raw)) != len(raw):
        problems.append("completion_consumer 'events' lists a type twice")
    for event_type in raw:
        if event_type not in EVENT_TYPES:
            problems.append(f"unknown event type {event_type!r}")
            continue
        since = EVENT_TYPES[event_type][1]
        have = _version(version) if version else None
        if have is not None and have < _version(since):
            problems.append(
                f"event type {event_type!r} needs completion_consumer contract {since} or later"
            )
    return problems


def check_registration(ext_id: str, raw: Any) -> list[str]:
    """Every problem with a registration (dict, or a callable returning one)."""
    if callable(raw):
        raw = raw()
    if not isinstance(raw, dict):
        return ["the registration must be a dict"]
    problems = []
    if not ID_RE.match(ext_id):
        problems.append(f"extension ID {ext_id!r} must be lowercase letters, digits, . _ -")
    if raw.get("id", ext_id) != ext_id:
        problems.append(f"'id' {raw.get('id')!r} differs from the entry point name")
    contract = _text(raw, "contract")
    if contract is None:
        problems.append("'contract' must be a non-empty string")
    elif not supports(contract, REGISTRATION_CONTRACTS):
        problems.append(f"registration format {contract} is not one of {REGISTRATION_CONTRACTS}")
    if "name" in raw and _text(raw, "name") is None:
        problems.append("'name' must be a non-empty string")

    caps = raw.get("capabilities")
    if not isinstance(caps, dict) or not caps:
        problems.append("'capabilities' must name at least one capability")
        caps = {}
    for name, cap in caps.items():
        if name not in CAPABILITY_CONTRACTS:
            problems.append(f"unknown capability {name!r}")
            continue
        if not isinstance(cap, dict):
            problems.append(f"capability {name!r} must be an object")
            continue
        version = _text(cap, "contract")
        if version is None or not VERSION_RE.match(version):
            problems.append(f"capability {name!r}: 'contract' must be MAJOR.MINOR")
        elif not supports(version, CAPABILITY_CONTRACTS[name]):
            problems.append(
                f"{name} contract {version} is unknown to this kit "
                f"(knows {', '.join(CAPABILITY_CONTRACTS[name])})"
            )
        target = cap.get("deliver")
        if name != "completion_consumer" and "events" in cap:
            problems.append(f"{name} takes no 'events'")
        if name == "completion_consumer":
            problems += _events_problems(cap, version)
            if not isinstance(target, str) or not TARGET_RE.match(target):
                problems.append("completion_consumer needs 'deliver': 'module:function'")
            elif find_spec(target.split(":")[0]) is None:
                problems.append(f"completion_consumer: module of {target} is not installed")

    fields = raw.get("config", [])
    if not isinstance(fields, list):
        problems.append("'config' must be a list")
        fields = []
    for f in fields:
        problems += _field_problems(f)
    names = [f.get("name") for f in fields if isinstance(f, dict)]
    if len(names) != len(set(names)):
        problems.append("config field names must be unique")
    return problems


def installed_registration(ext_id: str) -> Any:
    """The registration an installed distribution declares under `ext_id`."""
    found = [ep for ep in entry_points(group=ENTRY_POINT_GROUP) if ep.name == ext_id]
    if not found:
        raise LookupError(f"no entry point {ext_id!r} in {ENTRY_POINT_GROUP}; is it installed?")
    if len(found) > 1:
        raise LookupError(f"{ext_id!r} is installed more than once")
    return found[0].load()
