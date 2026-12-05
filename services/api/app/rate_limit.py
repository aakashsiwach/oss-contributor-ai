"""Shared sliding-window API rate limiting.

Uses Redis sorted sets and a Lua script for atomic cross-instance decisions when
REDIS_URL is configured. In-memory buckets are an explicit single-instance mode only;
a configured but unavailable Redis backend fails closed rather than weakening limits.
"""

from __future__ import annotations

import hashlib
import ipaddress
import logging
import math
import time
from collections import OrderedDict, deque

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import RateLimitSettings

logger = logging.getLogger(__name__)

_EXEMPT_PATHS = frozenset({"/health", "/ready"})
_HEAVY_SUFFIXES = ("/plan", "/execute", "/validate", "/inspect", "/pull-request")
_WINDOW_SECONDS = 60.0
_WINDOW_MS = int(_WINDOW_SECONDS * 1000)

# KEYS[1] is one client/category bucket. Lua makes trim, count, add and expiry
# atomic so multiple Render instances cannot independently grant the same budget.
_REDIS_WINDOW_SCRIPT = """
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local count = redis.call('ZCARD', KEYS[1])
if count >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local retry_ms = window
  if oldest[2] then
    retry_ms = math.max(1, window - (now - tonumber(oldest[2])))
  end
  return {0, retry_ms, count}
end
redis.call('ZADD', KEYS[1], now, member)
redis.call('PEXPIRE', KEYS[1], window)
return {1, 0, count + 1}
"""


def _normalize_ip(raw: str) -> str | None:
    try:
        return str(ipaddress.ip_address(raw.strip()))
    except ValueError:
        return None


def _client_key(request: Request, trusted_proxy_hops: int = 0) -> str:
    peer = request.client.host if request.client else "unknown"
    if trusted_proxy_hops > 0:
        hops = [h for h in request.headers.get("X-Forwarded-For", "").split(",") if h.strip()]
        # Trust only the address appended by the outermost configured proxy.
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
    if len(windows) < max_keys:
        return
    while windows:
        _, oldest = next(iter(windows.items()))
        if oldest and oldest[-1] > window_start:
            break
        windows.popitem(last=False)
    while len(windows) >= max_keys:
        windows.popitem(last=False)


async def _redis_window_decision(
    redis_client: object, *, key: str, limit: int, now_ms: int
) -> tuple[bool, int, int]:
    """Return (allowed, retry_after_seconds, current_count) atomically via Redis."""
    result = await redis_client.eval(  # type: ignore[attr-defined]
        _REDIS_WINDOW_SCRIPT,
        1,
        key,
        now_ms,
        _WINDOW_MS,
        limit,
        f"{now_ms}:{time.time_ns()}",
    )
    allowed, retry_ms, count = (int(value) for value in result)
    return bool(allowed), max(1, math.ceil(retry_ms / 1000)), count


class RateLimitMiddleware:
    """Per-client sliding-window limiter, shared through Redis when available."""

    def __init__(self, app: ASGIApp, settings: RateLimitSettings | None = None) -> None:
        self.app = app
        self.settings = settings or RateLimitSettings()
        self._windows: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self._redis_warning_logged = False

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

        bucket_name, limit = _bucket_limit(request.method, request.url.path, runtime_cfg)
        client_key = _client_key(request, runtime_cfg.trusted_proxy_hops)
        redis_client = getattr(app_state, "redis_client", None) if app_state is not None else None
        decision: tuple[bool, int, int] | None = None
        redis_required = bool(
            getattr(getattr(app_state, "settings", None), "redis_url", None)
        )

        if redis_required and redis_client is None:
            response = JSONResponse(
                status_code=503,
                content={"detail": "Distributed rate limiting is unavailable."},
                headers={"Retry-After": "5"},
            )
            await response(scope, receive, send)
            return

        if redis_client is not None:
            # Hash the address so Redis keys do not contain raw client IP addresses.
            client_digest = hashlib.sha256(client_key.encode("utf-8")).hexdigest()
            redis_key = f"oca:rate-limit:v1:{bucket_name}:{client_digest}"
            try:
                decision = await _redis_window_decision(
                    redis_client,
                    key=redis_key,
                    limit=limit,
                    now_ms=time.time_ns() // 1_000_000,
                )
                if app_state is not None:
                    app_state.redis_available = True
            except Exception as exc:  # noqa: BLE001
                if app_state is not None:
                    app_state.redis_available = False
                if not self._redis_warning_logged:
                    logger.error(
                        "Redis rate limiting failed (%s); rejecting requests until "
                        "distributed coordination is restored.",
                        type(exc).__name__,
                    )
                    self._redis_warning_logged = True
                response = JSONResponse(
                    status_code=503,
                    content={"detail": "Distributed rate limiting is temporarily unavailable."},
                    headers={"Retry-After": "5"},
                )
                await response(scope, receive, send)
                return

        if decision is None and redis_required:
            response = JSONResponse(
                status_code=503,
                content={"detail": "Distributed rate limiting is unavailable."},
                headers={"Retry-After": "5"},
            )
            await response(scope, receive, send)
            return

        if decision is None:
            windows = self._windows
            if app_state is not None:
                shared = getattr(app_state, "_rate_limit_windows", None)
                if shared is None:
                    shared = OrderedDict()
                    app_state._rate_limit_windows = shared
                windows = shared

            key = (client_key, bucket_name)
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
                decision = (False, retry_after, len(dq))
            else:
                dq.append(now)
                decision = (True, 0, len(dq))

        allowed, retry_after, current_count = decision
        remaining = max(0, limit - current_count)
        if not allowed:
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
