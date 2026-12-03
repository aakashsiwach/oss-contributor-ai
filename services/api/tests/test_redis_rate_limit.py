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
