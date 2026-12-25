"""A fake Enc0re core that speaks the completion consumer contract 2.0 over HTTP.

    with FakeConsumerCore() as core:
        core.queue(sample_event(), sample_event(manual=True))
        my_consumer.poll_once(core.url, core.token)
        assert core.unacknowledged() == []

It implements `GET /api/consumer/v2/consumer`, `GET /api/consumer/v2/events`
and `POST /api/consumer/v2/acks` with the core's rules: bearer token, disabled
consumer, the `limit` range, oldest first, leases, and acknowledgements (an
unknown or already delivered event id is `ignored`, not an error). It also
takes the consumer's own reports, `POST /api/consumer/v2/status` (kept in
`statuses` by key) and `POST /api/consumer/v2/logs` (kept in `logs`).

Leases: a handed-out event is not handed out again until its lease runs out.
`expire_leases()` ends every lease at once, as if `lease_seconds` had passed,
so a test can check that a consumer copes with getting an event again.
"""

from __future__ import annotations

import json
import secrets
import threading
import uuid
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from enc0re_testkit.contract import MAX_LOG_BYTES, ContractError, check_log_batch

PREFIX = "/api/consumer/v2"
CONTRACTS = ("2.0", "2.1")
LEASE_SECONDS = 300
DEFAULT_LIMIT = 50
MAX_LIMIT = 100
MAX_ACKS = 500
MAX_ACK_BYTES = 256 * 1024
MAX_ERROR_CHARS = 500
MAX_STATUS_BYTES = 64 * 1024
STATUS_STATES = ("ok", "degraded", "down")


class ConsumerContractError(Exception):
    def __init__(self, status: int, code: str, message: str, errors: list | None = None) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.errors = status, code, message, errors

    def detail(self) -> dict:
        detail = {"code": self.code, "message": self.message}
        if self.errors is not None:
            detail["errors"] = self.errors
        return detail


def check_ack(body: Any) -> tuple[list[str], list[tuple[str, str]]]:
    """The core's rules for an acknowledgement: (delivered ids, [(id, error)])."""
    errors: list[dict] = []

    def err(where: str, message: str) -> None:
        errors.append({"field": where, "message": message})

    if not isinstance(body, dict):
        raise ConsumerContractError(
            422,
            "invalid_ack",
            "The acknowledgement is not valid.",
            [{"field": "", "message": "The body must be an object."}],
        )
    for key in body:
        if key not in ("delivered", "failed"):
            err(key, "Unknown field.")
    lists = {}
    for name in ("delivered", "failed"):
        value = body.get(name)
        if value is None:
            lists[name] = []
        elif isinstance(value, list):
            lists[name] = value
        else:
            err(name, "Must be a list.")
            lists[name] = []
    seen: set[str] = set()

    def event_id(where: str, value: Any) -> str | None:
        try:
            parsed = str(uuid.UUID(value)) if isinstance(value, str) else None
        except ValueError:
            parsed = None
        if parsed is None:
            err(where, "Must be an event id (a UUID).")
        elif parsed in seen:
            err(where, "This event is acknowledged twice.")
            return None
        else:
            seen.add(parsed)
        return parsed

    delivered: list[str] = []
    failed: list[tuple[str, str]] = []
    if len(lists["delivered"]) + len(lists["failed"]) > MAX_ACKS:
        err("", f"At most {MAX_ACKS} events in one acknowledgement.")
    else:
        for i, value in enumerate(lists["delivered"]):
            if (parsed := event_id(f"delivered.{i}", value)) is not None:
                delivered.append(parsed)
        for i, item in enumerate(lists["failed"]):
            if not isinstance(item, dict):
                err(f"failed.{i}", "Must be an object with event_id and error.")
                continue
            for key in item:
                if key not in ("event_id", "error"):
                    err(f"failed.{i}.{key}", "Unknown field.")
            parsed = event_id(f"failed.{i}.event_id", item.get("event_id"))
            text = item.get("error")
            if not isinstance(text, str) or not text.strip():
                err(
                    f"failed.{i}.error",
                    "Must be a non-empty string: what went wrong, for managers.",
                )
            elif parsed is not None:
                failed.append((parsed, text.strip()[:MAX_ERROR_CHARS]))
    if errors:
        raise ConsumerContractError(422, "invalid_ack", "The acknowledgement is not valid.", errors)
    return delivered, failed


def check_status(body: Any) -> dict:
    """The core's rules for a status report (extension-status contract)."""

    def refuse(message: str) -> ConsumerContractError:
        return ConsumerContractError(422, "invalid_status", message, [])

    if not isinstance(body, dict):
        raise refuse("The body must be a JSON object.")
    key = body.get("key")
    if not isinstance(key, str) or not 1 <= len(key) <= 64 or not key.isascii():
        raise refuse("'key' must be a string of 1 to 64 ASCII characters.")
    label = body.get("label")
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
        raise refuse("'label' must be a string of 1 to 80 characters.")
    if body.get("state") not in STATUS_STATES:
        raise refuse(f"'state' must be one of {', '.join(STATUS_STATES)}.")
    if body.get("detail") is not None and not isinstance(body["detail"], str):
        raise refuse("'detail' must be a string.")
    ttl = body.get("ttl_seconds", 300)
    if isinstance(ttl, bool) or not isinstance(ttl, int) or not 30 <= ttl <= 86400:
        raise refuse("'ttl_seconds' must be a whole number from 30 to 86400.")
    return body


@dataclass
class Delivery:
    event: dict
    status: str = "pending"  # pending, delivered or failed
    leased: bool = False
    attempts: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass
class FakeConsumerCore:
    name: str = "my-consumer"
    label: str = "My consumer"
    events: tuple[str, ...] = ("claim.completed",)
    enabled: bool = True
    token: str = field(default_factory=lambda: "cc_" + secrets.token_urlsafe(16))
    deliveries: dict[str, Delivery] = field(default_factory=dict)
    # Every request: (method, path, status, body, answer).
    requests: list[tuple[str, str, int, Any, Any]] = field(default_factory=list)
    # The consumer's status reports, the latest for each key.
    statuses: dict[str, dict] = field(default_factory=dict)
    # Log entries the consumer sent, in order.
    logs: list[dict] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------- server

    def start(self) -> FakeConsumerCore:
        fake = self

        class Handler(_Handler):
            pass

        Handler.fake = fake
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> FakeConsumerCore:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    @property
    def url(self) -> str:
        assert self._server, "start the fake core first"
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    # ------------------------------------------------------------- test API

    def queue(self, *events: dict) -> None:
        """Events written by the core, oldest first."""
        with self._lock:
            for event in events:
                self.deliveries[event["event_id"]] = Delivery(event)

    def expire_leases(self) -> None:
        with self._lock:
            for d in self.deliveries.values():
                d.leased = False

    def delivered(self) -> list[str]:
        return [i for i, d in self.deliveries.items() if d.status == "delivered"]

    def failures(self) -> dict[str, list[str]]:
        return {i: d.errors for i, d in self.deliveries.items() if d.errors}

    def unacknowledged(self) -> list[str]:
        """Events still pending that nobody reported as failed."""
        return [i for i, d in self.deliveries.items() if d.status == "pending" and not d.errors]

    def rejected(self) -> list[tuple[str, str, int, Any, Any]]:
        return [r for r in self.requests if r[2] >= 400]

    # ------------------------------------------------------------- the contract

    def info(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "enabled": self.enabled,
            "events": list(self.events),
            "contracts": list(CONTRACTS),
            "lease_seconds": LEASE_SECONDS,
        }

    def lease(self, limit: int) -> dict:
        out = []
        for d in self.deliveries.values():
            if len(out) == limit:
                break
            if d.status == "pending" and not d.leased:
                d.leased = True
                d.attempts += 1
                out.append(d.event)
        return {"events": out, "lease_seconds": LEASE_SECONDS}

    def acknowledge(self, body: Any) -> dict:
        delivered, failed = check_ack(body)
        answer = {"delivered": 0, "failed": 0, "ignored": []}
        for event_id in delivered:
            d = self.deliveries.get(event_id)
            if d is None or d.status == "delivered":
                answer["ignored"].append(event_id)
            else:
                d.status, d.leased = "delivered", False
                answer["delivered"] += 1
        for event_id, error in failed:
            d = self.deliveries.get(event_id)
            if d is None or d.status != "pending":
                answer["ignored"].append(event_id)
            else:
                d.errors.append(error)
                answer["failed"] += 1
        return answer


class _Handler(BaseHTTPRequestHandler):
    fake: FakeConsumerCore

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def _send(self, status: int, answer: Any, body: Any = None) -> None:
        data = json.dumps(answer).encode()
        self.fake.requests.append((self.command, self.path, status, body, answer))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, exc: ConsumerContractError, body: Any = None) -> None:
        self._send(exc.status, {"detail": exc.detail()}, body)

    def _authorized(self) -> bool:
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        return scheme.lower() == "bearer" and secrets.compare_digest(token.strip(), self.fake.token)

    def _refusal(self) -> ConsumerContractError | None:
        if not self._authorized():
            return ConsumerContractError(401, "bad_token", "Missing or unknown consumer token.")
        return None

    def _disabled(self) -> ConsumerContractError | None:
        if not self.fake.enabled:
            return ConsumerContractError(403, "consumer_disabled", "This consumer is disabled.")
        return None

    def do_GET(self) -> None:  # noqa: N802
        url = urlsplit(self.path)
        if url.path not in (PREFIX + "/consumer", PREFIX + "/events"):
            return self._send(404, {"detail": "Not Found"})
        with self.fake._lock:
            if refusal := self._refusal():
                return self._error(refusal)
            if url.path == PREFIX + "/consumer":
                return self._send(200, self.fake.info())
            raw = (parse_qs(url.query).get("limit") or [None])[0]
            limit = DEFAULT_LIMIT
            if raw is not None:
                try:
                    limit = int(raw.strip())
                except ValueError:
                    return self._error(
                        ConsumerContractError(422, "invalid_query", "limit must be a whole number.")
                    )
                if not 1 <= limit <= MAX_LIMIT:
                    return self._error(
                        ConsumerContractError(
                            422, "invalid_query", f"limit must be between 1 and {MAX_LIMIT}."
                        )
                    )
            if disabled := self._disabled():
                return self._error(disabled)
            self._send(200, self.fake.lease(limit))

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path in (PREFIX + "/status", PREFIX + "/logs"):
            return self._report(length, raw)
        if self.path != PREFIX + "/acks":
            return self._send(404, {"detail": "Not Found"})
        with self.fake._lock:
            if refusal := self._refusal():
                return self._error(refusal)
            if length > MAX_ACK_BYTES:
                return self._error(
                    ConsumerContractError(413, "body_too_large", "The body must be at most 256 KB.")
                )
            try:
                body = json.loads(raw)
            except ValueError:
                return self._error(
                    ConsumerContractError(422, "invalid_ack", "The body is not JSON.", [])
                )
            try:
                check_ack(body)  # validated before the consumer's state, as the core does
            except ConsumerContractError as exc:
                return self._error(exc, body)
            if disabled := self._disabled():
                return self._error(disabled, body)
            self._send(200, self.fake.acknowledge(body), body)

    def _report(self, length: int, raw: bytes) -> None:
        status = self.path.endswith("/status")
        code = "invalid_status" if status else "invalid_logs"
        limit = MAX_STATUS_BYTES if status else MAX_LOG_BYTES
        with self.fake._lock:
            if refusal := self._refusal():
                return self._error(refusal)
            if length > limit:
                return self._error(
                    ConsumerContractError(
                        413, "body_too_large", f"The body must be at most {limit // 1024} KB."
                    )
                )
            try:
                body = json.loads(raw)
            except ValueError:
                return self._error(ConsumerContractError(422, code, "The body is not JSON.", []))
            # Stored while the consumer is paused, too, as the core does.
            try:
                if status:
                    check_status(body)
                    self.fake.statuses[body["key"]] = body
                    return self._send(200, {"key": body["key"], "state": body["state"]}, body)
                entries = check_log_batch(body)
            except ConsumerContractError as exc:
                return self._error(exc, body)
            except ContractError as exc:
                return self._error(ConsumerContractError(exc.status, code, str(exc), []), body)
            self.fake.logs.extend(entries)
            self._send(200, {"stored": len(entries), "dropped": 0}, body)
