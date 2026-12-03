"""Sliding-window rate-limiting middleware per Threat T6.

Applies separate per-minute budgets for read, write, and heavy/expensive
endpoints, keyed by client IP, returning HTTP 429 with ``Retry-After`` and
``X-RateLimit-*`` headers. Health probes (``/health``, ``/ready``) are exempt so
uptime monitors never get throttled.

Keying rules (security-relevant):
- Client-controlled values never choose the bucket. The session cookie is not used
  (an unvalidated cookie value would give every request a fresh budget), and
  ``X-Forwarded-For`` is only read when ``trusted_proxy_hops`` > 0, taking the entry
  appended by the outermost trusted proxy rather than the client-supplied first hop.
- Bucket storage is bounded: idle buckets are dropped and, past
  ``max_tracked_clients``, the least-recently-used buckets are evicted.
"""

from __future__ import annotations

import ipaddress
import math
import time
from collections import OrderedDict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import RateLimitSettings

_EXEMPT_PATHS = frozenset({"/health", "/ready"})
_HEAVY_SUFFIXES = ("/plan", "/execute", "/validate", "/inspect", "/pull-request")
_WINDOW_SECONDS = 60.0


def _normalize_ip(raw: str) -> str | None:
    try:
        return str(ipaddress.ip_address(raw.strip()))
    except ValueError:
        return None


def _client_key(request: Request, trusted_proxy_hops: int = 0) -> str:
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_hops > 0:
        hops = [h for h in request.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
        # Each trusted proxy appends the address it received the request from, so the
        # Nth entry from the right was written by our outermost trusted proxy. Anything
        # further left is client-controlled and ignored.
        if len(hops) >= trusted_proxy_hops:
            candidate = _normalize_ip(hops[-trusted_proxy_hops])
            if candidate is not None:
                return f"ip:{candidate}"
    return f"ip:{peer}"


def _bucket_limit(method: str, path: str, settings: RateLimitSettings) -> tuple[str, int]:
    upper = method.upper()
    if any(path.endswith(suffix) for suffix in _HEAVY_SUFFIXES):
        return "heavy", settings.heavy_per_minute
    if upper in {"POST", "PUT", "PATCH", "DELETE"}:
        return "write", settings.write_per_minute
    return "read", settings.read_per_minute


def _evict(
    windows: OrderedDict[tuple[str, str], deque[float]], window_start: float, max_keys: int
) -> None:
    """Keep bucket storage bounded before inserting a new key.

    Least-recently-used buckets sit at the front. Idle ones (no hits inside the
    window) are dropped first; if the table is still full, the oldest are evicted.
    """
    if len(windows) < max_keys:
        return
    while windows:
        _, oldest = next(iter(windows.items()))
        if oldest and oldest[-1] > window_start:
            break
        windows.popitem(last=False)
    while len(windows) >= max_keys:
        windows.popitem(last=False)


class RateLimitMiddleware:
    """In-memory per-instance sliding window rate limiter (60s window)."""

    def __init__(self, app: ASGIApp, settings: RateLimitSettings | None = None) -> None:
        self.app = app
        self.settings = settings or RateLimitSettings()
        self._windows: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        app_state = getattr(scope.get("app"), "state", None)
        runtime_cfg: RateLimitSettings = (
            getattr(getattr(app_state, "settings", None), "rate_limit", None) or self.settings
        )
        if not runtime_cfg.enabled:
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive=receive)
        if request.url.path in _EXEMPT_PATHS or request.method.upper() == "OPTIONS":
            await self.app(scope, receive, send)
            return

        windows = self._windows
        if app_state is not None:
            shared = getattr(app_state, "_rate_limit_windows", None)
            if shared is None:
                shared = OrderedDict()
                app_state._rate_limit_windows = shared
            windows = shared

        bucket_name, limit = _bucket_limit(request.method, request.url.path, runtime_cfg)
        key = (_client_key(request, runtime_cfg.trusted_proxy_hops), bucket_name)
        now = time.monotonic()
        window_start = now - _WINDOW_SECONDS

        dq = windows.get(key)
        if dq is None:
            _evict(windows, window_start, runtime_cfg.max_tracked_clients)
            dq = deque()
            windows[key] = dq
        else:
            windows.move_to_end(key)
        while dq and dq[0] <= window_start:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, math.ceil(_WINDOW_SECONDS - (now - dq[0])))
            response = JSONResponse(
                status_code=429,
                content={"detail": "Rate limit exceeded. Try again later."},
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )
            await response(scope, receive, send)
            return

        dq.append(now)
        remaining = max(0, limit - len(dq))

        async def send_with_headers(message):  # type: ignore[no-untyped-def]
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.extend(
                    [
                        (b"x-ratelimit-limit", str(limit).encode("ascii")),
                        (b"x-ratelimit-remaining", str(remaining).encode("ascii")),
                    ]
                )
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
