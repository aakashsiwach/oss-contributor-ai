"""Sliding-window rate-limiting middleware per Threat T6.

Applies separate per-minute budgets for read, write, and heavy/expensive
endpoints, keyed by authenticated session fingerprint or client IP, returning
HTTP 429 with ``Retry-After`` and ``X-RateLimit-*`` headers. Health probes
(``/health``, ``/ready``) are exempt so uptime monitors never get throttled.
"""

from __future__ import annotations

import hashlib
import math
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import RateLimitSettings

_EXEMPT_PATHS = frozenset({"/health", "/ready"})
_HEAVY_SUFFIXES = ("/plan", "/execute", "/validate", "/inspect", "/pull-request")


def _client_key(request: Request) -> str:
    session_cookie = request.cookies.get("oss_session")
    if session_cookie:
        digest = hashlib.sha256(session_cookie.encode("utf-8")).hexdigest()[:16]
        return f"sess:{digest}"
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        first_hop = forwarded.split(",", 1)[0].strip()
        if first_hop:
            return f"ip:{first_hop}"
    client = request.client
    return f"ip:{client.host if client else 'unknown'}"


def _bucket_limit(method: str, path: str, settings: RateLimitSettings) -> tuple[str, int]:
    upper = method.upper()
    if any(path.endswith(suffix) for suffix in _HEAVY_SUFFIXES):
        return "heavy", settings.heavy_per_minute
    if upper in {"POST", "PUT", "PATCH", "DELETE"}:
        return "write", settings.write_per_minute
    return "read", settings.read_per_minute


class RateLimitMiddleware:
    """In-memory per-instance sliding window rate limiter (60s window)."""

    def __init__(self, app: ASGIApp, settings: RateLimitSettings | None = None) -> None:
        self.app = app
        self.settings = settings or RateLimitSettings()
        self._windows: dict[tuple[str, str], deque[float]] = defaultdict(deque)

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
                shared = defaultdict(deque)
                app_state._rate_limit_windows = shared
            windows = shared

        bucket_name, limit = _bucket_limit(request.method, request.url.path, runtime_cfg)
        key = (_client_key(request), bucket_name)
        now = time.monotonic()
        window_start = now - 60.0

        dq = windows[key]
        while dq and dq[0] <= window_start:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, math.ceil(60.0 - (now - dq[0])))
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
