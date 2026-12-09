"""Extension registration (docs/reference/contracts/extensions.md).

An extension is a Python distribution with one entry point in the group
`enc0re.extensions`. The entry point's name is the extension's stable ID and
its value is a registration: a plain dict (or a zero-argument callable that
returns one), so an extension needs nothing from the core to declare itself.

The core loads only extensions the operator lists in ENC0RE_EXTENSIONS.
`enc0re extensions` reads the registrations of every installed one;
`enc0re check` refuses to start when an enabled one is missing, invalid,
incompatible with this core's contracts, or lacks required configuration.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from importlib import import_module
from importlib.metadata import EntryPoint, entry_points
from importlib.util import find_spec
from typing import Any

from enc0re.config import get_config
from enc0re.event_types import DEFAULT_EVENTS, EVENT_TYPES
from enc0re.version import CONTRACTS, DEPRECATED_CONTRACTS

ENTRY_POINT_GROUP = "enc0re.extensions"
REGISTRATION_CONTRACT = "extension"
# Capability -> the contract its version refers to.
CAPABILITIES = {
    "release_source": "release_source",
    "completion_consumer": "completion_consumer",
}
FIELD_TYPES = ("string", "int", "bool", "path", "url")
BOOL_VALUES = ("1", "0", "true", "false", "yes", "no", "on", "off")
ID_RE = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")
ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
VERSION_RE = re.compile(r"^(\d+)\.(\d+)$")
TARGET_RE = re.compile(r"^[A-Za-z_][\w.]*:[A-Za-z_][\w.]*$")


class RegistrationError(ValueError):
    pass


@dataclass(frozen=True)
class ConfigField:
    name: str
    type: str
    secret: bool
    required: bool
    description: str


@dataclass(frozen=True)
class Capability:
    name: str
    contract: str  # the contract version the extension was written against
    target: str | None = None  # "module:attr" for loaded capabilities
    # Event types a completion consumer receives (default: claim.completed).
    events: tuple[str, ...] = ()


@dataclass(frozen=True)
class Extension:
    id: str
    name: str
    version: str
    capabilities: dict[str, Capability]
    config: tuple[ConfigField, ...]


@dataclass
class Status:
    id: str
    enabled: bool
    installed: bool
    extension: Extension | None = None
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# ------------------------------------------------------------- versions


def _parse_version(value: Any) -> tuple[int, int]:
    m = VERSION_RE.match(value) if isinstance(value, str) else None
    if not m:
        raise RegistrationError(f"contract version {value!r} is not MAJOR.MINOR")
    return int(m[1]), int(m[2])


def supports(required: str, supported: Iterable[str]) -> str | None:
    """The supported version that serves `required`, or None.

    Minor versions are additive, so 1.3 serves an extension written for 1.0;
    a different major never does.
    """
    major, minor = _parse_version(required)
    best = None
    for v in supported:
        s_major, s_minor = _parse_version(v)
        if s_major == major and s_minor >= minor and (best is None or s_minor > best[1]):
            best = (v, s_minor)
    return best[0] if best else None


# ------------------------------------------------------------- parsing


def _text(obj: dict, key: str, default: str | None = None) -> str:
    value = obj.get(key, default)
    if not isinstance(value, str) or not value.strip():
        raise RegistrationError(f"{key!r} must be a non-empty string")
    return value


def _field(raw: Any) -> ConfigField:
    if not isinstance(raw, dict):
        raise RegistrationError("each config field must be an object")
    name = _text(raw, "name")
    if not ENV_RE.match(name):
        raise RegistrationError(f"config field {name!r} must be an environment variable name")
    kind = raw.get("type", "string")
    if kind not in FIELD_TYPES:
        raise RegistrationError(f"config field {name!r}: type must be one of {FIELD_TYPES}")
    for flag in ("secret", "required"):
        if not isinstance(raw.get(flag, False), bool):
            raise RegistrationError(f"config field {name!r}: {flag!r} must be true or false")
    return ConfigField(
        name=name,
        type=kind,
        secret=raw.get("secret", False),
        required=raw.get("required", False),
        description=str(raw.get("description", "")),
    )


def _events(cap: dict, version: str) -> tuple[str, ...]:
    """A consumer's event types: its `events` list, or claim.completed."""
    raw = cap.get("events")
    if raw is None:
        return DEFAULT_EVENTS
    if not isinstance(raw, list) or not raw or not all(isinstance(e, str) for e in raw):
        raise RegistrationError("completion_consumer 'events' must be a non-empty list of strings")
    if len(set(raw)) != len(raw):
        raise RegistrationError("completion_consumer 'events' lists a type twice")
    for event_type in raw:
        if event_type not in EVENT_TYPES:
            raise RegistrationError(
                f"unknown event type {event_type!r} (this core sends {', '.join(EVENT_TYPES)})"
            )
        since = EVENT_TYPES[event_type][1]
        if _parse_version(version) < _parse_version(since):
            raise RegistrationError(
                f"event type {event_type!r} needs completion_consumer contract {since} or later"
            )
    return tuple(raw)


def parse_registration(ext_id: str, raw: Any, dist_version: str | None) -> Extension:
    """Validate a registration. The format is in docs/reference/contracts/extensions.md."""
    if callable(raw):
        raw = raw()
    if not isinstance(raw, dict):
        raise RegistrationError("the registration must be a dict")
    if not ID_RE.match(ext_id):
        raise RegistrationError(
            f"extension ID {ext_id!r} must be lowercase letters, digits, '.', '_' or '-'"
        )
    if raw.get("id", ext_id) != ext_id:
        raise RegistrationError(f"'id' {raw.get('id')!r} differs from the entry point name")
    contract = _text(raw, "contract")
    if not supports(contract, CONTRACTS[REGISTRATION_CONTRACT]):
        raise RegistrationError(
            f"registration format {contract} is not supported "
            f"(this core reads {', '.join(CONTRACTS[REGISTRATION_CONTRACT])})"
        )

    caps_raw = raw.get("capabilities")
    if not isinstance(caps_raw, dict) or not caps_raw:
        raise RegistrationError("'capabilities' must name at least one capability")
    capabilities = {}
    for name, cap in caps_raw.items():
        if name not in CAPABILITIES:
            raise RegistrationError(
                f"unknown capability {name!r} (this core knows {', '.join(CAPABILITIES)})"
            )
        if not isinstance(cap, dict):
            raise RegistrationError(f"capability {name!r} must be an object")
        version = _text(cap, "contract")
        _parse_version(version)
        target = cap.get("deliver")
        if name == "completion_consumer" and (
            not isinstance(target, str) or not TARGET_RE.match(target)
        ):
            raise RegistrationError("completion_consumer needs 'deliver': 'module:function'")
        events: tuple[str, ...] = ()
        if name == "completion_consumer":
            events = _events(cap, version)
        elif "events" in cap:
            raise RegistrationError(f"{name} takes no 'events'")
        capabilities[name] = Capability(name=name, contract=version, target=target, events=events)

    fields_raw = raw.get("config", [])
    if not isinstance(fields_raw, list):
        raise RegistrationError("'config' must be a list")
    fields = tuple(_field(f) for f in fields_raw)
    names = [f.name for f in fields]
    if len(names) != len(set(names)):
        raise RegistrationError("config field names must be unique")

    return Extension(
        id=ext_id,
        name=_text(raw, "name", ext_id),
        version=dist_version or str(raw.get("version") or "unknown"),
        capabilities=capabilities,
        config=fields,
    )


# ------------------------------------------------------------- checking


def _config_problems(ext: Extension, env: dict[str, str]) -> list[str]:
    """Required fields that are unset and values of the wrong type. Never echoes values."""
    problems = []
    for f in ext.config:
        value = env.get(f.name, "")
        if not value:
            if f.required:
                problems.append(f"required setting {f.name} is not set")
            continue
        if f.type == "int" and not re.fullmatch(r"[+-]?\d+", value.strip()):
            problems.append(f"{f.name} must be a whole number")
        elif f.type == "bool" and value.strip().lower() not in BOOL_VALUES:
            problems.append(f"{f.name} must be true or false")
        elif f.type == "url" and not re.match(r"^[a-z][a-z0-9+.-]*://\S+$", value.strip()):
            problems.append(f"{f.name} must be a URL")
    return problems


def check_extension(ext: Extension, env: dict[str, str] | None = None) -> Status:
    status = Status(id=ext.id, enabled=False, installed=True, extension=ext)
    for cap in ext.capabilities.values():
        contract = CAPABILITIES[cap.name]
        served_by = supports(cap.contract, CONTRACTS[contract])
        if served_by is None:
            status.problems.append(
                f"{cap.name} needs contract {cap.contract}; this core supports "
                f"{', '.join(CONTRACTS[contract])}"
            )
        elif served_by in DEPRECATED_CONTRACTS.get(contract, {}):
            status.warnings.append(
                f"{cap.name} uses contract {served_by}, deprecated: "
                f"{DEPRECATED_CONTRACTS[contract][served_by]}"
            )
        if cap.target and _find_spec(cap.target.split(":")[0]) is None:
            status.problems.append(f"{cap.name}: module of {cap.target} is not installed")
    status.problems += _config_problems(ext, dict(os.environ) if env is None else env)
    return status


def _find_spec(module: str):
    try:
        return find_spec(module)
    except (ImportError, ValueError):
        return None


# ------------------------------------------------------------- discovery


def _entry_points() -> list[EntryPoint]:
    return list(entry_points(group=ENTRY_POINT_GROUP))


def enabled_ids() -> list[str]:
    return sorted({n.strip() for n in get_config().extensions.split(",") if n.strip()})


def inspect(include_disabled: bool = False) -> list[Status]:
    """Status of every enabled extension (and every installed one if asked).

    Reading a registration imports the module that holds it, so extensions
    keep their registration in a light module.
    """
    enabled = set(enabled_ids())
    by_id: dict[str, list[EntryPoint]] = {}
    for ep in _entry_points():
        by_id.setdefault(ep.name, []).append(ep)
    wanted = enabled | (set(by_id) if include_disabled else set())
    out = []
    for ext_id in sorted(wanted):
        eps = by_id.get(ext_id, [])
        if not eps:
            out.append(
                Status(
                    id=ext_id,
                    enabled=True,
                    installed=False,
                    problems=[f"not installed: no entry point {ext_id!r} in {ENTRY_POINT_GROUP}"],
                )
            )
            continue
        if len(eps) > 1:
            dists = sorted({ep.dist.name for ep in eps if ep.dist} or {"?"})
            out.append(
                Status(
                    id=ext_id,
                    enabled=ext_id in enabled,
                    installed=True,
                    problems=[f"installed more than once ({', '.join(dists)})"],
                )
            )
            continue
        ep = eps[0]
        try:
            ext = parse_registration(ext_id, ep.load(), ep.dist.version if ep.dist else None)
        except Exception as exc:  # a broken extension must not stop the others
            reason = str(exc) if isinstance(exc, RegistrationError) else repr(exc)
            out.append(
                Status(
                    id=ext_id,
                    enabled=ext_id in enabled,
                    installed=True,
                    problems=[f"invalid registration: {reason}"],
                )
            )
            continue
        status = check_extension(ext)
        status.enabled = ext_id in enabled
        out.append(status)
    return out


def load_target(target: str) -> Callable:
    module, _, attr = target.partition(":")
    obj: Any = import_module(module)
    for part in attr.split("."):
        obj = getattr(obj, part)
    return obj
