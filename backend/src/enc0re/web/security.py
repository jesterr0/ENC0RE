"""Web hardening: a limit on failed logins, and security headers on every response.

The failed-login limit is kept in memory: the web server is one process, and a
restart forgetting the counts is harmless. It counts per client address, which
is the proxy-corrected one when ENC0RE_FORWARDED_ALLOW_IPS trusts the proxy;
behind a proxy that isn't trusted, every member shares the proxy's address
(docs/operating/installation.md, step 5).
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable

log = logging.getLogger("enc0re.auth")

# Failed logins allowed per client address within the window.
LOGIN_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60
# Password reset requests (sign-in page) per client address within the window.
RESET_REQUESTS = 5
RESET_REQUEST_WINDOW_SECONDS = 60 * 60


class FailureLimiter:
    """Counts failures per key in a sliding window."""

    def __init__(
        self,
        limit: int,
        window: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
        what: str = "failed attempts",
    ) -> None:
        self.limit = limit
        self.what = what
        self.window = window
        self._clock = clock
        self._max_keys = max_keys
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()  # sync routes run in a thread pool

    def retry_after(self, key: str) -> int | None:
        """Seconds until `key` may try again, or None when it may try now."""
        with self._lock:
            times = self._recent(key, self._clock())
            if times is None or len(times) < self.limit:
                return None
            return max(1, math.ceil(times[0] + self.window - self._clock()))

    def fail(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            if key not in self._failures and len(self._failures) >= self._max_keys:
                self._sweep(now)
            times = self._failures.setdefault(key, deque())
            self._drop_old(times, now)
            times.append(now)
            if len(times) == self.limit:
                log.warning(
                    "login: %s %s from %s within %d min; refusing more for now",
                    self.limit,
                    self.what,
                    key,
                    self.window // 60,
                )

    def clear(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def _recent(self, key: str, now: float) -> deque[float] | None:
        times = self._failures.get(key)
        if times is not None:
            self._drop_old(times, now)
            if not times:
                del self._failures[key]
                return None
        return times

    def _drop_old(self, times: deque[float], now: float) -> None:
        while times and times[0] <= now - self.window:
            times.popleft()

    def _sweep(self, now: float) -> None:
        for key in list(self._failures):
            self._recent(key, now)
        # Still full (a flood from many addresses): forget the oldest entries.
        while len(self._failures) >= self._max_keys:
            del self._failures[next(iter(self._failures))]


# Added to every response unless the route set the header itself (media files
# have a stricter Content-Security-Policy of their own).
SECURITY_HEADERS: dict[bytes, bytes] = {
    b"x-content-type-options": b"nosniff",
    # No framing by other sites (clickjacking); both forms for older browsers.
    b"x-frame-options": b"DENY",
    b"content-security-policy": b"frame-ancestors 'none'",
    # Invite and reset links carry their token in the path: never send it elsewhere.
    b"referrer-policy": b"no-referrer",
    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
}


class SecurityHeaders:
    """ASGI middleware adding SECURITY_HEADERS, and `no-store` on API responses."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = scope["path"].startswith("/api/")

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                for name, value in SECURITY_HEADERS.items():
                    if name not in present:
                        headers.append((name, value))
                # API answers can hold members' data: no browser or proxy cache.
                if is_api and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
