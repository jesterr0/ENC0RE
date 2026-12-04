"""A fake Enc0re core that speaks the release source contract over HTTP.

    with FakeCore() as core:
        my_adapter.run(core.url, core.token)
        assert core.rejected() == []
        print(core.snapshot())

It implements `GET /api/ingest/v1/source` and `POST /api/ingest/v1/sightings`
with the core's rules: bearer token, disabled source, 2 MB body limit, contract
version, all-or-nothing batch validation, checkpoint stored with the batch,
and replay (identical content is `unchanged`). It does no matching.

Faults for testing an adapter's recovery: `fail_post(n, mode)` makes the n-th
POST fail, either before anything is stored (`"before_store"`, a 503) or after
the batch was stored with the connection dropped before the answer
(`"lost_response"`).
"""

from __future__ import annotations

import json
import secrets
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Literal

from enc0re_testkit.contract import (
    MAX_BODY_BYTES,
    SUPPORTED_CONTRACTS,
    ContractError,
    check_batch,
)

PREFIX = "/api/ingest/v1"
FaultMode = Literal["before_store", "lost_response"]


@dataclass
class Request:
    """One request the adapter made, and what the fake core answered."""

    method: str
    path: str
    status: int
    body: Any = None  # the parsed JSON body (POST), or None
    answer: Any = None  # the JSON answer, or None when the connection was dropped

    @property
    def sighting_ids(self) -> list[str]:
        items = self.body.get("sightings") if isinstance(self.body, dict) else None
        return [s.get("source_item_id") for s in items or [] if isinstance(s, dict)]


@dataclass
class FakeCore:
    name: str = "testkit"
    label: str = "Test kit"
    mode: str = "trusted"  # trusted, review or observe (contract 1.1)
    enabled: bool = True
    contracts: tuple[str, ...] = SUPPORTED_CONTRACTS
    token: str = field(default_factory=lambda: "cs_" + secrets.token_urlsafe(16))
    checkpoint: str | None = None
    sightings: dict[str, dict] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self._faults: dict[int, FaultMode] = {}
        self._posts = 0
        self._server: ThreadingHTTPServer | None = None

    # ------------------------------------------------------------ lifecycle

    def start(self) -> FakeCore:
        core = self

        class Handler(_Handler):
            fake = core

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        return self

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> FakeCore:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()

    @property
    def url(self) -> str:
        assert self._server, "start the fake core first"
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    # ------------------------------------------------------------ test helpers

    def fail_post(self, n: int, mode: FaultMode = "before_store") -> None:
        """Make the n-th POST (1-based, counted from now) fail."""
        with self._lock:
            self._faults[self._posts + n] = mode

    def posts(self) -> list[Request]:
        return [r for r in self.requests if r.method == "POST"]

    def rejected(self) -> list[Request]:
        """Requests the core refused (4xx), with the reason in `answer`."""
        return [r for r in self.requests if 400 <= r.status < 500]

    def snapshot(self) -> dict[str, dict]:
        """Stored sightings by source_item_id, comparable across fake cores."""
        with self._lock:
            return {
                k: {**v, "published_at": v["published_at"].isoformat()}
                for k, v in sorted(self.sightings.items())
            }

    # ------------------------------------------------------------ the contract

    def source_info(self) -> dict:
        return {
            "name": self.name,
            "label": self.label,
            "mode": self.mode,
            "trusted": self.mode == "trusted",
            "enabled": self.enabled,
            "checkpoint": self.checkpoint,
            "contracts": list(self.contracts),
        }

    def submit(self, payload: Any) -> dict:
        """Store one batch like the core does. Raises ContractError."""
        if not self.enabled:
            raise ContractError(403, "source_disabled", "This source is disabled.")
        checkpoint, items = check_batch(payload, self.contracts)
        created = updated = unchanged = 0
        for item in items:
            key = item.pop("source_item_id")
            old = self.sightings.get(key)
            if old is None:
                created += 1
            elif old == item:
                unchanged += 1
            else:
                updated += 1
            self.sightings[key] = item
        if checkpoint is not None:
            self.checkpoint = checkpoint
        return {
            "contract": payload["contract"],
            "accepted": len(items),
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "checkpoint": self.checkpoint,
        }


class _Handler(BaseHTTPRequestHandler):
    fake: FakeCore

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def _send(self, status: int, answer: Any, body: Any = None) -> None:
        data = json.dumps(answer).encode()
        # Record before answering: once the adapter has its answer, a check may
        # read `requests` at once, before this thread would get to it.
        self.fake.requests.append(Request(self.command, self.path, status, body, answer))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _error(self, exc: ContractError, body: Any = None) -> None:
        self._send(exc.status, {"detail": exc.detail()}, body)

    def _authorized(self) -> bool:
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        return scheme.lower() == "bearer" and secrets.compare_digest(token.strip(), self.fake.token)

    def do_GET(self) -> None:  # noqa: N802
        if self.path != PREFIX + "/source":
            return self._send(404, {"detail": "Not Found"})
        with self.fake._lock:
            if not self._authorized():
                return self._error(ContractError(401, "bad_token", "Missing or unknown token."))
            self._send(200, self.fake.source_info())

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path != PREFIX + "/sightings":
            return self._send(404, {"detail": "Not Found"})
        fake = self.fake
        with fake._lock:
            if not self._authorized():
                return self._error(ContractError(401, "bad_token", "Missing or unknown token."))
            if length > MAX_BODY_BYTES:
                return self._error(
                    ContractError(413, "batch_too_large", "The body must be at most 2048 KB.")
                )
            try:
                body = json.loads(raw)
            except ValueError:
                return self._error(
                    ContractError(422, "invalid_batch", "The body is not JSON.", errors=[])
                )
            fake._posts += 1
            fault = fake._faults.pop(fake._posts, None)
            if fault == "before_store":
                return self._send(
                    503,
                    {"detail": {"code": "unavailable", "message": "Injected failure."}},
                    body,
                )
            try:
                answer = fake.submit(body)
            except ContractError as exc:
                return self._error(exc, body)
            if fault == "lost_response":
                # Stored, but the adapter never hears back.
                fake.requests.append(Request("POST", self.path, 0, body, None))
                self.close_connection = True
                self.connection.shutdown(2)
                return None
            self._send(200, answer, body)
