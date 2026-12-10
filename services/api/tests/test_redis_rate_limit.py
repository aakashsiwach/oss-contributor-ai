import asyncio

from app.config import load_settings
from app.rate_limit import _redis_window_decision


class FakeRedis:
    def __init__(self, result):
        self.calls = []
        self.result = result

    async def eval(self, *args):
        self.calls.append(args)
        return self.result


def test_load_settings_reads_redis_url(monkeypatch):
    monkeypatch.setenv("REDIS_URL", "rediss://default:secret@example.upstash.io:6379")
    assert load_settings().redis_url == "rediss://default:secret@example.upstash.io:6379"


def test_redis_rate_limit_decision_allows_and_uses_atomic_script():
    redis = FakeRedis([1, 0, 3])
    allowed, retry_after, count = asyncio.run(
        _redis_window_decision(redis, key="oca:rate-limit:test", limit=10, now_ms=123456)
    )

    assert allowed is True
    assert retry_after == 1
    assert count == 3
    assert redis.calls[0][0].count("ZREMRANGEBYSCORE") == 1
    assert redis.calls[0][1:5] == (1, "oca:rate-limit:test", 123456, 60_000)


def test_redis_rate_limit_decision_rejects_and_returns_retry_after():
    redis = FakeRedis([0, 2501, 10])
    allowed, retry_after, count = asyncio.run(
        _redis_window_decision(redis, key="oca:rate-limit:test", limit=10, now_ms=123456)
    )

    assert allowed is False
    assert retry_after == 3
    assert count == 10


class BrokenRedis:
    def __init__(self):
        self.pings = 0

    async def ping(self):
        self.pings += 1
        raise ConnectionError("redis unavailable")

    async def eval(self, *args):
        raise ConnectionError("redis unavailable")


class RecoveringRedis:
    """Fails until ``healthy`` is flipped, then behaves like a permissive Redis."""

    def __init__(self):
        self.healthy = False
        self.pings = 0
        self.evals = 0

    async def ping(self):
        self.pings += 1
        if not self.healthy:
            raise ConnectionError("redis unavailable")
        return True

    async def eval(self, *args):
        if not self.healthy:
            raise ConnectionError("redis unavailable")
        self.evals += 1
        return [1, 0, 1]


def _state(redis_client, **rate_limit_overrides):
    from types import SimpleNamespace

    from app.config import RateLimitSettings

    return SimpleNamespace(
        settings=SimpleNamespace(
            rate_limit=RateLimitSettings(**rate_limit_overrides),
            redis_url="rediss://shared.example",
        ),
        redis_client=redis_client,
        redis_available=False,
    )


def _call(middleware, state, path="/api/v1/opportunities", method="GET"):
    from types import SimpleNamespace

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 80),
        "app": SimpleNamespace(state=state),
    }
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(middleware(scope, receive, send))
    return sent[0]


async def _ok_app(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b""})


def _middleware():
    from app.config import RateLimitSettings
    from app.rate_limit import RateLimitMiddleware

    return RateLimitMiddleware(_ok_app, RateLimitSettings())


def test_load_settings_reads_require_redis(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_REQUIRE_REDIS", raising=False)
    assert load_settings().rate_limit.require_redis is False
    monkeypatch.setenv("RATE_LIMIT_REQUIRE_REDIS", "true")
    assert load_settings().rate_limit.require_redis is True


def test_redis_down_without_require_falls_back_to_local_limits(caplog):
    middleware = _middleware()
    state = _state(BrokenRedis(), read_per_minute=2)

    with caplog.at_level("WARNING", logger="app.rate_limit"):
        first = _call(middleware, state)
        second = _call(middleware, state)
        third = _call(middleware, state)

    assert first["status"] == 200
    assert second["status"] == 200
    # Process-local buckets still enforce the limit while Redis is down.
    assert third["status"] == 429
    assert state.redis_available is False
    warnings = [r for r in caplog.records if "Redis unavailable" in r.getMessage()]
    assert len(warnings) == 1


def test_redis_down_with_require_fails_closed_except_bootstrap_paths():
    middleware = _middleware()
    state = _state(BrokenRedis(), require_redis=True)

    blocked = _call(middleware, state, "/api/v1/opportunities")
    assert blocked["status"] == 503
    assert (b"retry-after", b"5") in blocked["headers"]
    for path in ("/api/v1/auth/config", "/api/v1/auth/me", "/health", "/ready"):
        assert _call(middleware, state, path)["status"] == 200, path


def test_reconnect_probe_is_rate_limited_and_recovers():
    middleware = _middleware()
    redis = RecoveringRedis()
    state = _state(redis, redis_retry_seconds=30.0)

    assert _call(middleware, state)["status"] == 200
    assert redis.pings == 1
    # Within the backoff window no new probe is attempted.
    redis.healthy = True
    assert _call(middleware, state)["status"] == 200
    assert redis.pings == 1
    assert redis.evals == 0

    # After the backoff elapses the limiter reconnects and uses Redis again.
    state.redis_next_probe_at = 0.0
    assert _call(middleware, state)["status"] == 200
    assert redis.pings == 2
    assert redis.evals == 1
    assert state.redis_available is True


def test_missing_client_after_startup_failure_is_rebuilt_lazily(monkeypatch):
    from app import rate_limit

    rebuilt = RecoveringRedis()
    rebuilt.healthy = True
    monkeypatch.setattr(rate_limit, "build_redis_client", lambda url: rebuilt)
    middleware = _middleware()
    state = _state(None, require_redis=True)

    assert _call(middleware, state)["status"] == 200
    assert state.redis_client is rebuilt
    assert rebuilt.evals == 1


def test_github_rate_limit_publishes_and_honors_shared_cooldown():
    import httpx
    import pytest

    from app.github_client import GitHubClient, GitHubRateLimitError

    class CooldownRedis:
        def __init__(self):
            self.values = {}
            self.set_calls = []

        async def get(self, key):
            return self.values.get(key)

        async def ttl(self, key):
            return 37

        async def set(self, key, value, ex):
            self.values[key] = value
            self.set_calls.append((key, value, ex))

    redis = CooldownRedis()
    calls = 0

    def rate_limited(request):
        nonlocal calls
        calls += 1
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "45"},
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limited)) as http:
            client = GitHubClient(http_client=http, token="user-token", redis_client=redis)
            with pytest.raises(GitHubRateLimitError) as first:
                await client.get_repository("example", "repo")
            assert first.value.retry_after == 45
            assert redis.set_calls[0][2] == 45
            with pytest.raises(GitHubRateLimitError) as second:
                await client.get_repository("example", "repo")
            assert second.value.retry_after == 37

    asyncio.run(scenario())
    assert calls == 1


def test_github_rate_limit_falls_back_when_redis_get_times_out(caplog):
    import httpx
    import pytest

    from app.github_client import GitHubClient, GitHubRateLimitError

    class TimeoutOnGetRedis:
        async def get(self, key):
            raise TimeoutError("Redis read timed out")

        async def set(self, key, value, ex):
            raise AssertionError("Redis SET must not run after Redis GET fails")

    calls = 0

    def rate_limited(request):
        nonlocal calls
        calls += 1
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "45"},
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limited)) as http:
            client = GitHubClient(
                http_client=http,
                token="redis-get-timeout-token",
                redis_client=TimeoutOnGetRedis(),
            )
            with pytest.raises(GitHubRateLimitError) as first:
                await client.get_repository("example", "repo")
            assert first.value.retry_after == 45
            assert client._redis_client is None

            with pytest.raises(GitHubRateLimitError, match="process-local rate-limit cooldown"):
                await client.get_repository("example", "repo")

    with caplog.at_level("WARNING", logger="app.github_client"):
        asyncio.run(scenario())

    assert calls == 1
    assert "falling back to process-local cooldowns" in caplog.text


def test_github_rate_limit_falls_back_when_redis_set_times_out(caplog):
    import httpx
    import pytest

    from app.github_client import GitHubClient, GitHubRateLimitError

    class TimeoutOnSetRedis:
        def __init__(self):
            self.set_calls = 0

        async def get(self, key):
            return None

        async def set(self, key, value, ex):
            self.set_calls += 1
            raise TimeoutError("Redis write timed out")

    redis = TimeoutOnSetRedis()
    calls = 0

    def rate_limited(request):
        nonlocal calls
        calls += 1
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={"X-RateLimit-Remaining": "0", "Retry-After": "45"},
        )

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(rate_limited)) as http:
            client = GitHubClient(
                http_client=http,
                token="redis-set-timeout-token",
                redis_client=redis,
            )
            with pytest.raises(GitHubRateLimitError) as first:
                await client.get_repository("example", "repo")
            assert first.value.retry_after == 45
            assert redis.set_calls == 1
            assert client._redis_client is None

            with pytest.raises(GitHubRateLimitError, match="process-local rate-limit cooldown"):
                await client.get_repository("example", "repo")

    with caplog.at_level("WARNING", logger="app.github_client"):
        asyncio.run(scenario())

    assert calls == 1
    assert redis.set_calls == 1
    assert "using a process-local cooldown" in caplog.text


def test_user_github_client_skips_redis_while_unavailable(monkeypatch):
    from types import SimpleNamespace

    from app import user_github_client

    captured = {}

    class FakeGitHubClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr(user_github_client, "GitHubClient", FakeGitHubClient)
    monkeypatch.setattr(user_github_client, "_access_token", lambda request, user, session: "t")
    monkeypatch.setattr(
        user_github_client.auth_core,
        "get_settings",
        lambda request: SimpleNamespace(
            github_api_url="https://api.github.com", github_timeout_seconds=5
        ),
    )
    redis = object()
    for available, expected in ((False, None), (True, redis)):
        state = SimpleNamespace(http_client=None, redis_client=redis, redis_available=available)
        request = SimpleNamespace(app=SimpleNamespace(state=state))
        session = SimpleNamespace(get=lambda model, key: object())
        user_github_client.get_user_github_client(request, session, user_id="u")  # type: ignore[arg-type]
        assert captured["redis_client"] is expected


def test_slow_reconnect_probe_never_delays_requests():
    """Regression: once the backoff expired, every concurrent request ran its own
    probe against the dead Redis and they serialised (2s, 4s, 6s ...)."""
    import time
    from types import SimpleNamespace

    from app.config import RateLimitSettings
    from app.rate_limit import ensure_redis_available

    class HangingRedis:
        pings = 0

        async def ping(self):
            HangingRedis.pings += 1
            await asyncio.sleep(1.0)
            raise TimeoutError("Timeout connecting to server")

    state = SimpleNamespace(
        settings=SimpleNamespace(redis_url="redis://127.0.0.1:1/0"),
        redis_client=HangingRedis(),
        redis_available=False,
        redis_next_probe_at=0.0,
    )
    cfg = RateLimitSettings(redis_retry_seconds=30.0)

    async def scenario():
        started = time.monotonic()
        results = await asyncio.gather(*(ensure_redis_available(state, cfg) for _ in range(5)))
        elapsed = time.monotonic() - started
        # Let the single background probe finish and record the outage.
        await state.redis_probe_task
        return results, elapsed

    results, elapsed = asyncio.run(scenario())
    assert results == [None] * 5
    assert elapsed < 0.5
    assert HangingRedis.pings == 1
    assert state.redis_available is False
    assert state.redis_next_probe_at > 0


def test_worker_runs_github_jobs_without_redis_while_it_is_down(monkeypatch, caplog):
    """Regression: the worker handed a dead Redis client to the GitHub client, whose
    shared-cooldown check failed closed and failed every Discover stage."""
    import logging
    from types import SimpleNamespace

    from app import worker
    from app.config import RateLimitSettings

    built = []

    class DeadRedis:
        closed = False

        async def ping(self):
            raise TimeoutError("Timeout connecting to server")

        async def aclose(self):
            DeadRedis.closed = True

    def build(url):
        built.append(url)
        return DeadRedis()

    monkeypatch.setattr(worker, "build_redis_client", build)
    monkeypatch.setattr(
        worker,
        "_REDIS_PROBE_STATE",
        SimpleNamespace(redis_available=None, redis_next_probe_at=0.0, redis_outage_logged=False),
    )
    settings = SimpleNamespace(
        redis_url="redis://127.0.0.1:1/0", rate_limit=RateLimitSettings(redis_retry_seconds=30.0)
    )

    with caplog.at_level(logging.WARNING):
        assert asyncio.run(worker._connect_job_redis(settings)) is None
        # Within the backoff window the worker does not even build a client.
        assert asyncio.run(worker._connect_job_redis(settings)) is None
    assert len(built) == 1
    assert DeadRedis.closed is True
    assert caplog.text.count("Redis unavailable") == 1

    # RATE_LIMIT_REQUIRE_REDIS=true keeps failing closed: the client is passed through.
    strict = SimpleNamespace(
        redis_url="redis://127.0.0.1:1/0", rate_limit=RateLimitSettings(require_redis=True)
    )
    assert isinstance(asyncio.run(worker._connect_job_redis(strict)), DeadRedis)


def test_persistent_github_cooldown_key_is_repaired_with_bounded_expiry():
    import httpx
    import pytest

    from app.github_client import GitHubClient, GitHubRateLimitError

    class PersistentCooldownRedis:
        def __init__(self):
            self.expire_calls = []

        async def get(self, key):
            return "1"

        async def ttl(self, key):
            return -1  # Redis key exists but has no expiry.

        async def expire(self, key, seconds):
            self.expire_calls.append((key, seconds))
            return True

    redis = PersistentCooldownRedis()
    calls = 0

    def unexpected_request(request):
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"full_name": "example/repo"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected_request)) as http:
            client = GitHubClient(
                http_client=http,
                token="persistent-cooldown-token",
                redis_client=redis,
            )
            with pytest.raises(GitHubRateLimitError) as raised:
                await client.get_repository("example", "repo")
            assert raised.value.retry_after == 60
            assert "no expiry" in raised.value.detail

    asyncio.run(scenario())
    assert calls == 0
    assert len(redis.expire_calls) == 1
    assert redis.expire_calls[0][1] == 60


def test_parse_retry_after_accepts_http_date(monkeypatch):
    from datetime import UTC, datetime
    from email.utils import format_datetime

    import httpx

    from app.github_client import _parse_retry_after

    now = 1_800_000_000
    monkeypatch.setattr("app.github_client.time.time", lambda: now)
    retry_at = datetime.fromtimestamp(now + 120, tz=UTC)
    response = httpx.Response(
        429,
        headers={"Retry-After": format_datetime(retry_at, usegmt=True)},
    )

    assert _parse_retry_after(response) == 120

