"""Shared sliding-window API rate limiting.

Uses Redis sorted sets and a Lua script for atomic cross-instance decisions when
REDIS_URL is configured. When Redis is configured but unreachable the behaviour is
governed by ``RATE_LIMIT_REQUIRE_REDIS``:

* ``false`` (default): degrade to process-local buckets, log one warning per outage,
  and keep probing Redis at most every ``redis_retry_seconds``.
* ``true``: fail closed (503) for every request except health probes and the auth
  bootstrap endpoints, so the UI can still render an actionable error.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import logging
import math
import time
from collections import OrderedDict, deque
from types import SimpleNamespace
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import RateLimitSettings

logger = logging.getLogger(__name__)

_EXEMPT_PATHS = frozenset({"/health", "/ready"})
# Paths that must keep working when distributed limiting fails closed, so the web app can
# still bootstrap sign-in and explain the outage. They remain subject to local limits.
_FAIL_CLOSED_EXEMPT_PATHS = frozenset(
    {"/health", "/ready", "/api/v1/auth/config", "/api/v1/auth/me", "/api/v1/auth/session"}
)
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
        self._local_state = SimpleNamespace()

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
        path = request.url.path
        if path in _EXEMPT_PATHS or request.method.upper() == "OPTIONS":
            await self.app(scope, receive, send)
            return

        bucket_name, limit = _bucket_limit(request.method, path, runtime_cfg)
        client_key = _client_key(request, runtime_cfg.trusted_proxy_hops)
        state = app_state if app_state is not None else self._local_state
        redis_configured = bool(getattr(getattr(app_state, "settings", None), "redis_url", None))
        decision: tuple[bool, int, int] | None = None

        if redis_configured:
            redis_client = await ensure_redis_available(state, runtime_cfg)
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
                except Exception as exc:  # noqa: BLE001
                    mark_redis_unavailable(state, runtime_cfg, exc)

            fail_closed = runtime_cfg.require_redis and path not in _FAIL_CLOSED_EXEMPT_PATHS
            if decision is None and fail_closed:
                response = JSONResponse(
                    status_code=503,
                    content={"detail": "Distributed rate limiting is temporarily unavailable."},
                    headers={"Retry-After": "5"},
                )
                await response(scope, receive, send)
                return

        if decision is None:
            decision = self._local_decision(state, client_key, bucket_name, limit, runtime_cfg)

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

    def _local_decision(
        self,
        state: object,
        client_key: str,
        bucket_name: str,
        limit: int,
        runtime_cfg: RateLimitSettings,
    ) -> tuple[bool, int, int]:
        windows = getattr(state, "_rate_limit_windows", None)
        if windows is None:
            windows = self._windows
            try:
                state._rate_limit_windows = windows  # type: ignore[attr-defined]
            except AttributeError:
                pass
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
            return (False, retry_after, len(dq))
        dq.append(now)
        return (True, 0, len(dq))


def build_redis_client(redis_url: str) -> Any:
    """Create a reconnecting asyncio Redis client with short socket timeouts."""
    from redis.asyncio import Redis

    return Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_connect_timeout=2,
        socket_timeout=2,
        health_check_interval=30,
    )


def mark_redis_unavailable(state: Any, cfg: RateLimitSettings, exc: BaseException) -> None:
    """Record a Redis outage, schedule the next probe and warn once per outage."""
    was_available = getattr(state, "redis_available", None)
    state.redis_available = False
    state.redis_next_probe_at = time.monotonic() + cfg.redis_retry_seconds
    if was_available is not False or not getattr(state, "redis_outage_logged", False):
        mode = (
            "rejecting non-exempt requests (RATE_LIMIT_REQUIRE_REDIS=true)"
            if cfg.require_redis
            else "falling back to process-local rate limits"
        )
        logger.warning(
            "Redis unavailable (%s); %s. Reconnect is retried at most every %.0fs.",
            type(exc).__name__,
            mode,
            cfg.redis_retry_seconds,
        )
        state.redis_outage_logged = True


# How long the request that triggers a reconnect probe waits for it. A healthy Redis
# answers well within this; an unreachable one (connect timeout ~2s, longer on Windows)
# finishes in the background so no request is held up by an outage.
_PROBE_INLINE_WAIT_SECONDS = 0.05


async def _probe_redis(state: Any, cfg: RateLimitSettings) -> bool:
    try:
        client = getattr(state, "redis_client", None)
        if client is None:
            redis_url = getattr(getattr(state, "settings", None), "redis_url", None)
            if not redis_url:
                return False
            client = build_redis_client(redis_url)
            state.redis_client = client
        await client.ping()
    except Exception as exc:  # noqa: BLE001
        mark_redis_unavailable(state, cfg, exc)
        return False
    if getattr(state, "redis_outage_logged", False):
        logger.info("Redis reconnected; distributed rate limiting is restored.")
    state.redis_available = True
    state.redis_outage_logged = False
    state.redis_next_probe_at = 0.0
    return True


async def ensure_redis_available(state: Any, cfg: RateLimitSettings) -> Any | None:
    """Return a usable Redis client, lazily (re)connecting with a probe backoff.

    Returns ``None`` while Redis is unavailable. A client that failed to construct at
    startup is rebuilt here, so a boot-time outage never leaves a permanently dead
    limiter. At most one probe runs at a time and requests never wait on a slow one:
    the request that claims the probe waits briefly, every other request (and that one,
    if the probe is slow) proceeds with the fallback immediately.
    """
    client = getattr(state, "redis_client", None)
    if getattr(state, "redis_available", False) and client is not None:
        return client
    if time.monotonic() < getattr(state, "redis_next_probe_at", 0.0):
        return None
    running = getattr(state, "redis_probe_task", None)
    if running is not None and not running.done():
        return None
    # Claim the probe slot before awaiting so concurrent requests skip it.
    state.redis_next_probe_at = time.monotonic() + cfg.redis_retry_seconds
    task = asyncio.ensure_future(_probe_redis(state, cfg))
    state.redis_probe_task = task
    done, _ = await asyncio.wait({task}, timeout=_PROBE_INLINE_WAIT_SECONDS)
    if task in done and task.result():
        return getattr(state, "redis_client", None)
    return None
    if time.monotonic() < getattr(state, "redis_next_probe_at", 0.0):
        return None
    try:
        if client is None:
            redis_url = getattr(getattr(state, "settings", None), "redis_url", None)
            if not redis_url:
                return None
            client = build_redis_client(redis_url)
            state.redis_client = client
        await client.ping()
    except Exception as exc:  # noqa: BLE001
        mark_redis_unavailable(state, cfg, exc)
        return None
    if getattr(state, "redis_outage_logged", False):
        logger.info("Redis reconnected; distributed rate limiting is restored.")
    state.redis_available = True
    state.redis_outage_logged = False
    state.redis_next_probe_at = 0.0
    return client
