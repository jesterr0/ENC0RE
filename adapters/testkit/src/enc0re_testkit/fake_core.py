"""A fake Enc0re core that speaks the release source contract over HTTP.

    with FakeCore() as core:
        my_adapter.run(core.url, core.token)
        assert core.rejected() == []
        print(core.snapshot())

It implements `GET /api/ingest/v1/source` and `POST /api/ingest/v1/sightings`
with the core's rules: bearer token, disabled source, 2 MB body limit, contract
version, all-or-nothing batch validation, checkpoint stored with the batch,
and replay (identical content is `unchanged`). It does no matching.

Withdrawals: `POST /api/ingest/v1/withdrawals` (counts, replay-safe, the 30%
mass-withdrawal guard unless `force`) and `GET /api/ingest/v1/items` (live
IDs in a stable order, paged). A batch that sends a withdrawn item restores it.

Requests: the same three for the tracker's requests: `POST /requests`,
`POST /request-withdrawals` (the 30% guard only from 20 live requests) and
`GET /request-items`. Stored in `tracker_requests` (`requests` is the HTTP log).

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
from urllib.parse import parse_qs, urlsplit

from enc0re_testkit.contract import (
    MASS_WITHDRAWAL,
    MASS_WITHDRAWAL_MIN_REQUESTS,
    MAX_BODY_BYTES,
    MAX_ITEMS_PAGE,
    MAX_LOG_BYTES,
    SUPPORTED_CONTRACTS,
    ContractError,
    check_batch,
    check_log_batch,
    check_request_batch,
    check_withdrawal,
)

PREFIX = "/api/ingest/v1"
POST_PATHS = tuple(
    PREFIX + p for p in ("/sightings", "/withdrawals", "/requests", "/request-withdrawals", "/logs")
)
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
    mode: str = "trusted"  # trusted, review or observe
    enabled: bool = True
    contracts: tuple[str, ...] = SUPPORTED_CONTRACTS
    token: str = field(default_factory=lambda: "cs_" + secrets.token_urlsafe(16))
    checkpoint: str | None = None
    sightings: dict[str, dict] = field(default_factory=dict)
    # source_item_ids the adapter withdrew; still in `sightings`.
    withdrawn: set[str] = field(default_factory=set)
    # The tracker's requests by source_item_id, and those withdrawn.
    tracker_requests: dict[str, dict] = field(default_factory=dict)
    withdrawn_requests: set[str] = field(default_factory=set)
    # Entries the extension reported to POST /logs, in order.
    logs: list[dict] = field(default_factory=list)
    # The HTTP log: every call the adapter made.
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
        """Stored sightings by source_item_id, comparable across fake cores.

        A withdrawn one carries `"withdrawn": True`.
        """
        with self._lock:
            return {
                k: {
                    **v,
                    "published_at": v["published_at"].isoformat(),
                    **({"withdrawn": True} if k in self.withdrawn else {}),
                }
                for k, v in sorted(self.sightings.items())
            }

    def request_snapshot(self) -> dict[str, dict]:
        """Stored tracker requests by source_item_id; withdrawn ones say so."""
        with self._lock:
            return {
                k: {
                    **v,
                    "requested_at": v["requested_at"].isoformat(),
                    **({"withdrawn": True} if k in self.withdrawn_requests else {}),
                }
                for k, v in sorted(self.tracker_requests.items())
            }

    def live_ids(self) -> list[str]:
        """source_item_ids not withdrawn, in the order GET /items lists them."""
        with self._lock:
            return [k for k in self.sightings if k not in self.withdrawn]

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
            elif old == item and key not in self.withdrawn:
                unchanged += 1
            else:
                updated += 1  # changed, or restored after a withdrawal
            self.withdrawn.discard(key)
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

    def submit_requests(self, payload: Any) -> dict:
        """Store one batch of requests like the core does."""
        if not self.enabled:
            raise ContractError(403, "source_disabled", "This source is disabled.")
        items = check_request_batch(payload, self.contracts)
        created = updated = unchanged = 0
        for item in items:
            key = item.pop("source_item_id")
            old = self.tracker_requests.get(key)
            if old is None:
                created += 1
            elif old == item and key not in self.withdrawn_requests:
                unchanged += 1
            else:
                updated += 1
            self.withdrawn_requests.discard(key)
            self.tracker_requests[key] = item
        return {
            "contract": payload["contract"],
            "accepted": len(items),
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
        }

    def withdraw(self, payload: Any, *, requests: bool = False) -> dict:
        """Withdraw items or requests like the core does."""
        if not self.enabled:
            raise ContractError(403, "source_disabled", "This source is disabled.")
        ids, force = check_withdrawal(payload, self.contracts, requests=requests)
        store, withdrawn = (
            (self.tracker_requests, self.withdrawn_requests)
            if requests
            else (self.sightings, self.withdrawn)
        )
        known = [i for i in ids if i in store]
        live = [i for i in known if i not in withdrawn]
        total = len(store) - len(withdrawn)
        share, of = MASS_WITHDRAWAL
        minimum = MASS_WITHDRAWAL_MIN_REQUESTS if requests else 0
        if live and not force and total >= minimum and len(live) * of >= total * share:
            raise ContractError(
                409,
                "mass_withdrawal",
                f"This would withdraw {len(live)} of the source's {total} live items.",
                live=total,
                requested=len(live),
            )
        withdrawn.update(live)
        return {
            "contract": payload["contract"],
            "withdrawn": len(live),
            "unknown": len(ids) - len(known),
            "already_withdrawn": len(known) - len(live),
        }

    def items(self, cursor: str | None, limit: int, *, requests: bool = False) -> dict:
        """One page of live IDs (sightings or requests). The cursor is a position here."""
        if cursor and not cursor.isdigit():
            raise ContractError(422, "invalid_cursor", "The cursor is not one this core gave out.")
        store, withdrawn = (
            (self.tracker_requests, self.withdrawn_requests)
            if requests
            else (self.sightings, self.withdrawn)
        )
        after = int(cursor) if cursor else 0
        limit = max(1, min(limit, MAX_ITEMS_PAGE))
        keys = list(store)
        page: list[str] = []
        pos = after
        while pos < len(keys) and len(page) < limit:
            if keys[pos] not in withdrawn:
                page.append(keys[pos])
            pos += 1
        more = any(k not in withdrawn for k in keys[pos:])
        return {
            "contract": SUPPORTED_CONTRACTS[-1],
            "source_item_ids": page,
            "next_cursor": str(pos) if more else None,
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
        url = urlsplit(self.path)
        if url.path not in (PREFIX + "/source", PREFIX + "/items", PREFIX + "/request-items"):
            return self._send(404, {"detail": "Not Found"})
        with self.fake._lock:
            if not self._authorized():
                return self._error(ContractError(401, "bad_token", "Missing or unknown token."))
            if url.path == PREFIX + "/source":
                return self._send(200, self.fake.source_info())
            query = parse_qs(url.query)
            limit = (query.get("limit") or [""])[0]
            try:
                answer = self.fake.items(
                    (query.get("cursor") or [None])[0],
                    int(limit) if limit.isdigit() else MAX_ITEMS_PAGE,
                    requests=url.path == PREFIX + "/request-items",
                )
            except ContractError as exc:
                return self._error(exc)
            self._send(200, answer)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        if self.path not in POST_PATHS:
            return self._send(404, {"detail": "Not Found"})
        fake = self.fake
        with fake._lock:
            if not self._authorized():
                return self._error(ContractError(401, "bad_token", "Missing or unknown token."))
            if self.path == PREFIX + "/logs" and length > MAX_LOG_BYTES:
                return self._error(
                    ContractError(413, "batch_too_large", "The body must be at most 256 KB.")
                )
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
                if self.path == PREFIX + "/withdrawals":
                    answer = fake.withdraw(body)
                elif self.path == PREFIX + "/requests":
                    answer = fake.submit_requests(body)
                elif self.path == PREFIX + "/logs":
                    entries = check_log_batch(body)
                    fake.logs.extend(entries)
                    answer = {"stored": len(entries), "dropped": 0}
                elif self.path == PREFIX + "/request-withdrawals":
                    answer = fake.withdraw(body, requests=True)
                else:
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
