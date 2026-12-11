"""Release source contract 1.x rules, standard library only.

The same rules as the core's ingest (docs/reference/contracts/release-source.md), so an
adapter can be checked without installing the core. The core's test suite
runs a table of batches through both and fails when they disagree.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

SUPPORTED_CONTRACTS = ("1.0",)
# Withdrawals and GET /items came with 1.3; requests (and their withdrawals) with 1.4.
WITHDRAWAL_CONTRACTS = SUPPORTED_CONTRACTS
REQUEST_CONTRACTS = SUPPORTED_CONTRACTS
MAX_BATCH = 500
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_CHECKPOINT = 1024
MAX_ITEMS_PAGE = 5000
# A withdrawal of 3/10 of the source's live items or more needs "force": true.
MASS_WITHDRAWAL = (3, 10)
# ...but for requests only once the source has this many live ones.
MASS_WITHDRAWAL_MIN_REQUESTS = 20
MAX_REWARD = 10**17
REQUEST_STATUSES = ("open", "pending", "filled")

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")
IMDB = re.compile(r"^tt\d{1,10}$")
URL = re.compile(r"^https?://\S+$")
RFC3339 = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")
SCOPES = ("movie", "season", "episode", "multi_season")


class ContractError(Exception):
    """A refusal in the core's error shape: {"detail": {"code", "message", ...}}."""

    def __init__(self, status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def detail(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


def _int(value: Any, lo: int, hi: int | None = None) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= lo
        and (hi is None or value <= hi)
    )


def _text(value: Any, lo: int, hi: int) -> bool:
    return isinstance(value, str) and lo <= len(value) <= hi


def timestamp(value: Any) -> datetime | None:
    """An RFC 3339 string with an offset, as an aware datetime; None if invalid."""
    if not isinstance(value, str) or not RFC3339.match(value):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _slug(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if SLUG.match(value) and len(value) <= 32 else None


def _slug_or_list(value: Any) -> str | list[str] | None:
    if isinstance(value, list):
        if not 1 <= len(value) <= 8:
            return None
        slugs = [_slug(v) for v in value]
        return None if None in slugs else slugs
    return _slug(value)


def check_sighting(raw: Any) -> tuple[dict | None, list[tuple[str, str]]]:
    """(normalized sighting, [(field, message)]). The sighting is None when invalid."""
    if not isinstance(raw, dict):
        return None, [("", "must be an object")]
    errors: list[tuple[str, str]] = []

    def bad(field: str, message: str) -> None:
        errors.append((field, message))

    sid = raw.get("source_item_id")
    if not _text(sid, 1, 255):
        bad("source_item_id", "required, a string of 1 to 255 characters")
    name = raw.get("raw_name")
    if not _text(name, 1, 512) or not name.strip():
        bad("raw_name", "required, a non-blank string of at most 512 characters")
    published = timestamp(raw.get("published_at"))
    if published is None:
        bad("published_at", "required, an RFC 3339 timestamp string with an offset")
    url = raw.get("url")
    if url is not None and not (_text(url, 0, 2048) and URL.match(url)):
        bad("url", "an http or https URL of at most 2048 characters")
    ids, evidence = _ids_and_evidence(raw, bad)

    if errors:
        return None, errors
    return {
        "source_item_id": sid,
        "raw_name": name.strip(),
        "published_at": published.astimezone(UTC),
        "url": url,
        "external_ids": ids,
        "evidence": evidence,
    }, []


def _ids_and_evidence(raw: dict, bad: Any) -> tuple[dict, dict]:
    """`external_ids` and `evidence`, normalized; problems go to `bad(field, message)`."""
    ids: dict[str, Any] = {}
    raw_ids = raw.get("external_ids", {})
    if not isinstance(raw_ids, dict):
        bad("external_ids", "must be an object")
        raw_ids = {}
    tmdb = raw_ids.get("tmdb")
    if tmdb is not None:
        if not isinstance(tmdb, dict):
            bad("external_ids.tmdb", "must be an object")
        else:
            if tmdb.get("media_type") not in ("movie", "tv"):
                bad("external_ids.tmdb.media_type", "required, 'movie' or 'tv'")
            if not _int(tmdb.get("id"), 1):
                bad("external_ids.tmdb.id", "required, an integer above 0")
            ids["tmdb"] = {"media_type": tmdb.get("media_type"), "id": tmdb.get("id")}
    imdb = raw_ids.get("imdb")
    if imdb is not None:
        if not (isinstance(imdb, str) and IMDB.fullmatch(imdb)):
            bad("external_ids.imdb", "'tt' followed by digits")
        ids["imdb"] = imdb
    tvdb = raw_ids.get("tvdb")
    if tvdb is not None:
        if not _int(tvdb, 1):
            bad("external_ids.tvdb", "an integer above 0")
        ids["tvdb"] = tvdb

    evidence: dict[str, Any] = {}
    raw_ev = raw.get("evidence", {})
    if not isinstance(raw_ev, dict):
        bad("evidence", "must be an object")
        raw_ev = {}
    group = raw_ev.get("group")
    if group is not None:
        if not _text(group, 1, 64):
            bad("evidence.group", "a string of 1 to 64 characters")
        evidence["group"] = group
    scope = raw_ev.get("scope")
    if scope is not None:
        if scope not in SCOPES:
            bad("evidence.scope", f"one of {', '.join(SCOPES)}")
        evidence["scope"] = scope
    for key, hi in (("season", 9999), ("episode", 99999)):
        value = raw_ev.get(key)
        if value is not None:
            if not _int(value, 0, hi):
                bad(f"evidence.{key}", f"an integer from 0 to {hi}")
            evidence[key] = value
    for key in ("resolution", "dynamic_range", "cut", "extra"):
        value = raw_ev.get(key)
        if value is not None:
            slugs = _slug_or_list(value)
            if slugs is None:
                bad(f"evidence.{key}", "a lowercase slug or a list of 1 to 8 of them")
            evidence[key] = slugs
    attrs = raw_ev.get("attributes")
    if attrs is not None:
        if not isinstance(attrs, dict) or len(attrs) > 16:
            bad("evidence.attributes", "an object of at most 16 attributes")
        else:
            norm = {}
            for k, v in attrs.items():
                slug_k, slugs = _slug(k), _slug_or_list(v)
                if slug_k is None:
                    bad(f"evidence.attributes.{k}", "attribute keys are lowercase slugs")
                if slugs is None:
                    bad(f"evidence.attributes.{k}", "a lowercase slug or a list of 1 to 8")
                norm[slug_k or k] = slugs
            evidence["attributes"] = norm
    return ids, evidence


def check_batch(
    payload: Any, contracts: tuple[str, ...] | list[str] = SUPPORTED_CONTRACTS
) -> tuple[str | None, list[dict]]:
    """(checkpoint, normalized sightings) or ContractError listing every problem."""
    contract = payload.get("contract") if isinstance(payload, dict) else None
    if contract not in contracts:
        raise ContractError(
            422,
            "unsupported_contract",
            f"Contract {contract!r} is not supported.",
            supported=list(contracts),
        )
    errors: list[dict] = []
    checkpoint = payload.get("checkpoint")
    if checkpoint is not None and not _text(checkpoint, 0, MAX_CHECKPOINT):
        errors.append({"index": None, "field": "checkpoint", "message": "at most 1024 characters"})
    items = payload.get("sightings")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        errors.append(
            {"index": None, "field": "sightings", "message": f"a list of 1 to {MAX_BATCH}"}
        )
    if errors:
        raise ContractError(422, "invalid_batch", "The batch is not valid.", errors=errors)

    out: list[dict] = []
    seen: dict[str, int] = {}
    for i, raw in enumerate(items):
        sighting, problems = check_sighting(raw)
        errors += [{"index": i, "field": f, "message": m} for f, m in problems]
        if sighting is None:
            continue
        sid = sighting["source_item_id"]
        if sid in seen:
            errors.append(
                {
                    "index": i,
                    "field": "source_item_id",
                    "message": f"duplicates sighting {seen[sid]} in this batch",
                }
            )
            continue
        seen[sid] = i
        out.append(sighting)
    if errors:
        raise ContractError(422, "invalid_batch", "The batch is not valid.", errors=errors)
    return checkpoint, out


def check_withdrawal(
    payload: Any,
    contracts: tuple[str, ...] | list[str] = SUPPORTED_CONTRACTS,
    *,
    requests: bool = False,
) -> tuple[list[str], bool]:
    """(source_item_ids without repeats, force) or ContractError.

    Sighting withdrawals, or request withdrawals with `requests=True`.
    """
    contract = payload.get("contract") if isinstance(payload, dict) else None
    since = REQUEST_CONTRACTS if requests else WITHDRAWAL_CONTRACTS
    allowed = [c for c in contracts if c in since]
    if contract not in allowed:
        raise ContractError(
            422,
            "unsupported_contract",
            f"Contract {contract!r} has no withdrawals.",
            supported=allowed,
        )
    errors: list[dict] = []
    ids = payload.get("source_item_ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_BATCH:
        errors.append(
            {"index": None, "field": "source_item_ids", "message": f"a list of 1 to {MAX_BATCH}"}
        )
        ids = []
    for i, value in enumerate(ids):
        if not _text(value, 1, 255):
            errors.append(
                {"index": None, "field": f"source_item_ids.{i}", "message": "1 to 255 characters"}
            )
    force = payload.get("force", False)
    if not isinstance(force, bool):
        errors.append({"index": None, "field": "force", "message": "true or false"})
    if errors:
        raise ContractError(422, "invalid_batch", "The withdrawal is not valid.", errors=errors)
    return list(dict.fromkeys(ids)), force


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def check_request(raw: Any) -> tuple[dict | None, list[tuple[str, str]]]:
    """(normalized request, [(field, message)]). The request is None when invalid."""
    if not isinstance(raw, dict):
        return None, [("", "must be an object")]
    errors: list[tuple[str, str]] = []

    def bad(field: str, message: str) -> None:
        errors.append((field, message))

    sid = raw.get("source_item_id")
    if not _text(sid, 1, 255):
        bad("source_item_id", "required, a string of 1 to 255 characters")
    name = raw.get("name")
    if not _text(name, 1, 512) or not name.strip():
        bad("name", "required, a non-blank string of at most 512 characters")
    requested = timestamp(raw.get("requested_at"))
    if requested is None:
        bad("requested_at", "required, an RFC 3339 timestamp string with an offset")
    url = raw.get("url")
    if url is not None and not (_text(url, 0, 2048) and URL.match(url)):
        bad("url", "an http or https URL of at most 2048 characters")
    status = raw.get("status", "open")
    if status not in REQUEST_STATUSES:
        bad("status", f"one of {', '.join(REQUEST_STATUSES)}")
    claimed = raw.get("claimed_on_tracker")
    if claimed is not None and not isinstance(claimed, bool):
        bad("claimed_on_tracker", "true or false")
    reward = raw.get("reward")
    if reward is not None:
        if not isinstance(reward, dict):
            bad("reward", "must be an object")
        else:
            amount, unit = reward.get("amount"), reward.get("unit")
            if not (_number(amount) and 0 <= amount < MAX_REWARD):
                bad("reward.amount", "required, a number from 0")
            if not (_text(unit, 1, 16) and unit.strip()):
                bad("reward.unit", "required, a non-blank string of at most 16 characters")
            reward = {"amount": amount, "unit": unit.strip() if isinstance(unit, str) else unit}
    ids, evidence = _ids_and_evidence(raw, bad)

    if errors:
        return None, errors
    return {
        "source_item_id": sid,
        "name": name.strip(),
        "requested_at": requested.astimezone(UTC),
        "url": url,
        "status": status,
        "claimed_on_tracker": claimed,
        "reward": reward,
        "external_ids": ids,
        "evidence": evidence,
    }, []


def check_request_batch(
    payload: Any, contracts: tuple[str, ...] | list[str] = SUPPORTED_CONTRACTS
) -> list[dict]:
    """Normalized requests or ContractError listing every problem."""
    contract = payload.get("contract") if isinstance(payload, dict) else None
    allowed = [c for c in contracts if c in REQUEST_CONTRACTS]
    if contract not in allowed:
        raise ContractError(
            422,
            "unsupported_contract",
            f"Contract {contract!r} has no requests.",
            supported=allowed,
        )
    items = payload.get("requests")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        raise ContractError(
            422,
            "invalid_batch",
            "The batch is not valid.",
            errors=[{"index": None, "field": "requests", "message": f"a list of 1 to {MAX_BATCH}"}],
        )
    errors: list[dict] = []
    out: list[dict] = []
    seen: dict[str, int] = {}
    for i, raw in enumerate(items):
        request, problems = check_request(raw)
        errors += [{"index": i, "field": f, "message": m} for f, m in problems]
        if request is None:
            continue
        sid = request["source_item_id"]
        if sid in seen:
            errors.append(
                {
                    "index": i,
                    "field": "source_item_id",
                    "message": f"duplicates request {seen[sid]} in this batch",
                }
            )
            continue
        seen[sid] = i
        out.append(request)
    if errors:
        raise ContractError(422, "invalid_batch", "The batch is not valid.", errors=errors)
    return out


MAX_LOG_ENTRIES = 100
MAX_LOG_BYTES = 256 * 1024
LOG_LEVELS = ("warning", "error", "critical")


def check_log_batch(payload: Any) -> list[dict]:
    """The entries of a log report (release-source contract, "Log reports"), or ContractError."""

    def refuse(message: str) -> ContractError:
        return ContractError(422, "invalid_logs", message, errors=[])

    entries = payload.get("entries") if isinstance(payload, dict) else None
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_LOG_ENTRIES:
        raise refuse(f"The body needs 'entries': 1 to {MAX_LOG_ENTRIES} entries.")
    for index, item in enumerate(entries):
        where = f"entries[{index}]"
        if not isinstance(item, dict):
            raise refuse(f"{where} must be an object.")
        if not isinstance(item.get("level"), str) or item["level"].lower() not in LOG_LEVELS:
            raise refuse(f"{where}.level must be one of {', '.join(LOG_LEVELS)}.")
        if not isinstance(item.get("at"), str) or not RFC3339.match(item["at"]):
            raise refuse(f"{where}.at must be an RFC 3339 time with an offset.")
        if not _text(item.get("logger"), 1, 128):
            raise refuse(f"{where}.logger must be a string of 1 to 128 characters.")
        if not isinstance(item.get("message"), str) or not item["message"]:
            raise refuse(f"{where}.message must be a non-empty string.")
        if item.get("traceback") is not None and not isinstance(item["traceback"], str):
            raise refuse(f"{where}.traceback must be a string.")
    return entries
