import asyncio

import httpx
import pytest

from app.model_router import ModelRouteExhausted, ModelTarget, generate_with_fallback


class StubProvider:
    def __init__(self, name, result=None, error=None):
        self.name = name
        self.result = result or {"ok": True}
        self.error = error
        self.calls = 0

    async def generate_plan_json(self, *, system_prompt, user_payload):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


@pytest.mark.asyncio
def test_primary_success_does_not_call_fallback():
    primary = StubProvider("primary")
    fallback = StubProvider("fallback")
    result = asyncio.run(generate_with_fallback(
        primary=ModelTarget("openrouter", "model-a", primary),
        fallbacks=[ModelTarget("ollama", "model-b", fallback)],
        system_prompt="system",
        user_payload={},
    ))
    assert result.provider == "openrouter"
    assert result.fallback_used is False
    assert fallback.calls == 0


@pytest.mark.asyncio
def test_transient_primary_failure_uses_fallback():
    primary = StubProvider("primary", error=httpx.ConnectError("offline"))
    fallback = StubProvider("fallback")
    result = asyncio.run(generate_with_fallback(
        primary=ModelTarget("openrouter", "model-a", primary),
        fallbacks=[ModelTarget("ollama", "model-b", fallback)],
        system_prompt="system",
        user_payload={},
    ))
    assert result.provider == "ollama"
    assert result.fallback_used is True


@pytest.mark.asyncio
def test_auth_failure_does_not_fallback():
    request = httpx.Request("POST", "https://provider.test")
    response = httpx.Response(401, request=request)
    primary = StubProvider("primary", error=httpx.HTTPStatusError("unauthorized", request=request, response=response))
    fallback = StubProvider("fallback")
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(generate_with_fallback(
            primary=ModelTarget("openrouter", "model-a", primary),
            fallbacks=[ModelTarget("ollama", "model-b", fallback)],
            system_prompt="system",
            user_payload={},
        ))
    assert fallback.calls == 0


@pytest.mark.asyncio
def test_exhausted_retryable_targets_raise_safe_error():
    primary = StubProvider("primary", error=httpx.ConnectError("offline"))
    fallback = StubProvider("fallback", error=httpx.ConnectError("offline"))
    with pytest.raises(ModelRouteExhausted):
        asyncio.run(generate_with_fallback(
            primary=ModelTarget("openrouter", "model-a", primary),
            fallbacks=[ModelTarget("ollama", "model-b", fallback)],
            system_prompt="system",
            user_payload={},
            max_attempts=2,
        ))
    assert primary.calls == 2
    assert fallback.calls == 2
