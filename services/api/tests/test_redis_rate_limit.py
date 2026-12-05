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



def test_configured_redis_failure_does_not_fall_back_to_local_buckets():
    from types import SimpleNamespace

    from app.config import RateLimitSettings
    from app.rate_limit import RateLimitMiddleware

    class BrokenRedis:
        async def eval(self, *args):
            raise ConnectionError("redis unavailable")

    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = RateLimitMiddleware(app, RateLimitSettings())
    state = SimpleNamespace(
        settings=SimpleNamespace(
            rate_limit=RateLimitSettings(),
            redis_url="rediss://shared.example",
        ),
        redis_client=BrokenRedis(),
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/opportunities",
        "raw_path": b"/api/v1/opportunities",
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
    assert sent[0]["status"] == 503
    assert (b"retry-after", b"5") in sent[0]["headers"]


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
