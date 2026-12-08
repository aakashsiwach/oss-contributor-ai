"""Multi-provider support: registry, adapters, catalogs, error mapping, preview endpoint.

No test reaches a real provider: OpenAI-compatible calls use an httpx MockTransport,
and the Anthropic SDK runs for real against an httpx2 MockTransport.
"""

import asyncio
import json
from typing import Any

import anthropic
import httpx
import httpx2
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app import provider_adapters
from app.ai_provider_store import UserAIProvider
from app.auth import require_user
from app.crypto import TokenCipher
from app.main import app
from app.model_router import (
    BedrockConverseModelProvider,
    ModelTarget,
    is_retryable_provider_error,
    load_user_model_targets,
    prioritize_agent_model_targets,
)
from app.models import User
from app.provider_adapters import (
    PROVIDERS,
    AnthropicModelProvider,
    OpenAICompatibleModelProvider,
    ProviderConnectionError,
    ProviderHTTPError,
    ProviderRefusalError,
    describe_provider_error,
    fetch_model_catalog,
    parse_bedrock_credentials,
    parse_json_object,
)

CSRF = {"X-Requested-With": "oss-contributor-ai"}


# --- Registry ----------------------------------------------------------------------------


def test_registry_has_fixed_https_endpoints_for_hosted_providers() -> None:
    assert {"openrouter", "anthropic", "openai", "gemini", "groq", "mistral"} <= set(PROVIDERS)
    for spec in PROVIDERS.values():
        if spec.kind == "openai_compatible" and spec.id != "freellmapi":
            assert spec.base_url and spec.base_url.startswith("https://")
        if spec.id not in {"ollama", "freellmapi"}:
            assert spec.requires_api_key
    gateway = PROVIDERS["freellmapi"]
    assert gateway.base_url is None
    assert gateway.requires_api_key is True
    assert PROVIDERS["ollama"].requires_api_key is False


def test_bedrock_registry_and_credential_bundle_validation() -> None:
    assert PROVIDERS["bedrock"].kind == "bedrock"
    assert PROVIDERS["bedrock"].requires_api_key is True
    parsed = parse_bedrock_credentials(
        json.dumps(
            {
                "access_key_id": "AKIAEXAMPLE",
                "secret_access_key": "secret-value",
                "region": "us-east-1",
                "session_token": "temporary-session",
            }
        )
    )
    assert parsed == {
        "aws_access_key_id": "AKIAEXAMPLE",
        "aws_secret_access_key": "secret-value",
        "region_name": "us-east-1",
        "aws_session_token": "temporary-session",
    }
    with pytest.raises(ValueError, match="JSON object"):
        parse_bedrock_credentials("not-json")
    with pytest.raises(ValueError, match="require"):
        parse_bedrock_credentials(json.dumps({"access_key_id": "only-one-field"}))


# --- JSON parsing ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ['{"a": 1}', '```json\n{"a": 1}\n```', 'Here you go:\n{"a": 1}\nDone.'],
)
def test_parse_json_object_tolerates_fences_and_preambles(text: str) -> None:
    assert parse_json_object(text) == {"a": 1}


def test_parse_json_object_rejects_non_objects() -> None:
    with pytest.raises((ValueError, TypeError)):
        parse_json_object("[1, 2]")
    with pytest.raises(ValueError):
        parse_json_object("no json here")


# --- OpenAI-compatible adapter -----------------------------------------------------------


def _run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


def test_openai_compatible_adapter_posts_to_fixed_endpoint_and_reports_usage() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "auth": request.headers["Authorization"]})
        seen[-1]["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '```json\n{"plan": "ok"}\n```'}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
            },
        )

    adapter = OpenAICompatibleModelProvider(
        provider="groq",
        api_key="gsk_secret_key",
        model_name="some-model",
        timeout_seconds=5,
        max_output_tokens=256,
        transport=httpx.MockTransport(handler),
    )
    out = _run(adapter.generate_plan_json(system_prompt="Plan.", user_payload={"x": 1}))
    assert out == {"plan": "ok"}
    assert seen[0]["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert seen[0]["auth"] == "Bearer gsk_secret_key"
    assert seen[0]["body"]["response_format"] == {"type": "json_object"}
    assert seen[0]["body"]["max_tokens"] == 256
    assert adapter.last_usage["total_tokens"] == 10


def test_openai_uses_max_completion_tokens() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    adapter = OpenAICompatibleModelProvider(
        provider="openai",
        api_key="sk-test-key-123",
        model_name="m",
        timeout_seconds=5,
        max_output_tokens=100,
        transport=httpx.MockTransport(handler),
    )
    _run(adapter.generate_plan_json(system_prompt="s", user_payload={}))
    assert bodies[0]["max_completion_tokens"] == 100
    assert "max_tokens" not in bodies[0]


def test_openai_compatible_retries_once_without_json_mode_on_400() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format unsupported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"k": 2}'}}]})

    adapter = OpenAICompatibleModelProvider(
        provider="together",
        api_key="together-key",
        model_name="m",
        timeout_seconds=5,
        transport=httpx.MockTransport(handler),
    )
    assert _run(adapter.generate_plan_json(system_prompt="s", user_payload={})) == {"k": 2}
    assert len(bodies) == 2 and "response_format" not in bodies[1]


@pytest.mark.parametrize(("status", "retryable"), [(401, False), (400, False), (429, True)])
def test_openai_compatible_errors_are_normalized(status: int, retryable: bool) -> None:
    adapter = OpenAICompatibleModelProvider(
        provider="mistral",
        api_key="mistral-key",
        model_name="m",
        timeout_seconds=5,
        transport=httpx.MockTransport(lambda r: httpx.Response(status, json={})),
    )
    with pytest.raises(ProviderHTTPError) as exc:
        _run(adapter.generate_plan_json(system_prompt="s", user_payload={}))
    assert exc.value.status_code == status
    assert is_retryable_provider_error(exc.value) is retryable


def test_connection_failures_are_retryable() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    adapter = OpenAICompatibleModelProvider(
        provider="xai",
        api_key="xai-key-123",
        model_name="m",
        timeout_seconds=5,
        transport=httpx.MockTransport(boom),
    )
    with pytest.raises(ProviderConnectionError) as exc:
        _run(adapter.generate_plan_json(system_prompt="s", user_payload={}))
    assert is_retryable_provider_error(exc.value)


def test_error_messages_are_actionable_and_never_include_keys() -> None:
    status, detail, state = describe_provider_error(ProviderHTTPError("openai", 401), "OpenAI")
    assert status == 422 and "rejected the API key" in detail and state == "invalid_credentials"
    status, detail, _ = describe_provider_error(ProviderHTTPError("openai", 429), "OpenAI")
    assert status == 429 and "quota" in detail
    status, detail, _ = describe_provider_error(
        ProviderConnectionError("groq", timed_out=True), "Groq"
    )
    assert status == 504


# --- Catalogs ----------------------------------------------------------------------------


def test_catalog_handles_bare_list_and_gemini_prefix() -> None:
    def together(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.together.xyz/v1/models"
        return httpx.Response(200, json=[{"id": "meta/llama", "context_length": 8192}])

    items = _run(
        fetch_model_catalog(
            "together", api_key="k" * 10, base_url=None, transport=httpx.MockTransport(together)
        )
    )
    assert items == [
        {"id": "meta/llama", "name": "meta/llama", "free": None, "context_length": 8192}
    ]

    def gemini(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "models/gemini-x"}]})

    items = _run(
        fetch_model_catalog(
            "gemini", api_key="k" * 10, base_url=None, transport=httpx.MockTransport(gemini)
        )
    )
    assert items[0]["id"] == "gemini-x"


def test_catalog_401_raises_normalized_error() -> None:
    with pytest.raises(ProviderHTTPError) as exc:
        _run(
            fetch_model_catalog(
                "deepseek",
                api_key="k" * 10,
                base_url=None,
                transport=httpx.MockTransport(lambda r: httpx.Response(401, json={})),
            )
        )
    assert exc.value.status_code == 401


# --- Anthropic adapter (real SDK, mocked transport) --------------------------------------


def _anthropic_factory(handler):  # type: ignore[no-untyped-def]
    def factory(api_key: str, timeout: float) -> anthropic.AsyncAnthropic:
        return anthropic.AsyncAnthropic(
            api_key=api_key,
            max_retries=0,
            timeout=timeout,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        )

    return factory


def _message(content: list[dict[str, Any]], stop_reason: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 12, "output_tokens": 8},
    }


def test_anthropic_adapter_extracts_text_and_usage() -> None:
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(
            200,
            json=_message(
                [
                    {"type": "thinking", "thinking": "", "signature": "sig"},
                    {"type": "text", "text": '{"plan": "claude"}'},
                ]
            ),
        )

    adapter = AnthropicModelProvider(
        api_key="sk-ant-test-key",
        model_name="claude-opus-5-5",
        timeout_seconds=5,
        client_factory=_anthropic_factory(handler),
    )
    out = _run(adapter.generate_plan_json(system_prompt="Plan.", user_payload={"x": 1}))
    assert out == {"plan": "claude"}
    assert adapter.last_usage["total_tokens"] == 20
    request = requests[0]
    assert request.url.path == "/v1/messages"
    assert request.headers["authorization"] == "Bearer sk-ant-test-key"
    body = json.loads(request.content)
    assert body["model"] == "claude-opus-5-5"
    assert "temperature" not in body


def test_anthropic_refusal_is_not_retryable() -> None:
    handler = lambda r: httpx2.Response(
        200, json=_message([{"type": "text", "text": ""}], stop_reason="refusal")
    )
    adapter = AnthropicModelProvider(
        api_key="sk-ant-test-key",
        model_name="claude-opus-5-5",
        timeout_seconds=5,
        client_factory=_anthropic_factory(handler),
    )
    with pytest.raises(ProviderRefusalError) as exc:
        _run(adapter.generate_plan_json(system_prompt="s", user_payload={}))
    assert not is_retryable_provider_error(exc.value)


@pytest.mark.parametrize(("status", "retryable"), [(401, False), (429, True), (529, True)])
def test_anthropic_status_errors_are_normalized(status: int, retryable: bool) -> None:
    handler = lambda r: httpx2.Response(
        status, json={"type": "error", "error": {"type": "x", "message": "m"}}
    )
    adapter = AnthropicModelProvider(
        api_key="sk-ant-test-key",
        model_name="claude-opus-5-5",
        timeout_seconds=5,
        client_factory=_anthropic_factory(handler),
    )
    with pytest.raises(ProviderHTTPError) as exc:
        _run(adapter.generate_plan_json(system_prompt="s", user_payload={}))
    assert exc.value.status_code == status
    assert is_retryable_provider_error(exc.value) is retryable


def test_anthropic_catalog_lists_active_models() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            json={
                "data": [
                    {
                        "type": "model",
                        "id": "claude-opus-5-5",
                        "display_name": "Claude Opus 5.5",
                        "created_at": "2026-01-01T00:00:00Z",
                        "max_input_tokens": 1000000,
                    }
                ],
                "has_more": False,
                "first_id": "claude-opus-5-5",
                "last_id": "claude-opus-5-5",
            },
        )

    items = _run(
        fetch_model_catalog(
            "anthropic",
            api_key="sk-ant-test-key",
            base_url=None,
            anthropic_factory=_anthropic_factory(handler),
        )
    )
    assert items == [
        {
            "id": "claude-opus-5-5",
            "name": "Claude Opus 5.5",
            "free": False,
            "context_length": 1000000,
        }
    ]
    assert seen[0].url.path == "/v1/models"
    assert "lifecycle" in str(seen[0].url)


# --- Router target loading ---------------------------------------------------------------


def test_agent_profile_provider_priority_and_fallback_policy() -> None:
    primary = ModelTarget("openrouter", "profile-model", object())
    fallback = ModelTarget("anthropic", "fallback-model", object())
    targets = [fallback, primary]

    assert prioritize_agent_model_targets(
        targets,
        primary_provider="openrouter",
        fallback_enabled=False,
    ) == [primary]
    assert prioritize_agent_model_targets(
        targets,
        primary_provider="openrouter",
        fallback_enabled=True,
    ) == [primary, fallback]
    assert (
        prioritize_agent_model_targets(
            targets,
            primary_provider="missing",
            fallback_enabled=True,
        )
        == []
    )


def test_router_builds_adapters_for_every_hosted_provider(
    session_factory: sessionmaker[Session],
) -> None:
    cipher = TokenCipher((Fernet.generate_key().decode(),))
    with session_factory() as session:
        user = User(github_user_id=77001, github_login="multi", access_status="approved")
        session.add(user)
        session.flush()
        for priority, provider in enumerate(["anthropic", "openai", "gemini", "bedrock"]):
            credential = (
                json.dumps(
                    {
                        "access_key_id": "AKIAEXAMPLE",
                        "secret_access_key": "aws-secret",
                        "region": "us-east-1",
                    }
                )
                if provider == "bedrock"
                else f"{provider}-secret-key"
            )
            session.add(
                UserAIProvider(
                    user_id=user.id,
                    provider=provider,
                    selected_model=f"{provider}-model",
                    priority=priority,
                    encrypted_api_key=cipher.encrypt(credential),
                    last_validation_status="valid",
                )
            )
        session.commit()
        targets = load_user_model_targets(session, user_id=user.id, cipher=cipher)
    assert [t.provider for t in targets] == ["anthropic", "openai", "gemini", "bedrock"]
    assert isinstance(targets[0].adapter, AnthropicModelProvider)
    assert isinstance(targets[1].adapter, OpenAICompatibleModelProvider)
    assert isinstance(targets[3].adapter, BedrockConverseModelProvider)


# --- API: registry and preview -----------------------------------------------------------


@pytest.fixture
def approved_client(
    api_client: TestClient,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    with session_factory() as session:
        user = User(github_user_id=77002, github_login="preview", access_status="approved")
        session.add(user)
        session.commit()
        session.refresh(user)
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: user)
    cipher = TokenCipher((Fernet.generate_key().decode(),))
    monkeypatch.setattr(app.state, "token_cipher", cipher, raising=False)
    return api_client


def test_registry_endpoint_lists_providers(approved_client: TestClient) -> None:
    res = approved_client.get("/api/v1/ai/providers/registry")
    assert res.status_code == 200
    ids = [item["id"] for item in res.json()["items"]]
    assert ids[:2] == ["openrouter", "anthropic"] and "ollama" in ids
    assert "base_url" not in res.json()["items"][0]


def test_preview_lists_models_without_storing_the_key(
    approved_client: TestClient,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_catalog(provider, *, api_key, base_url, **kwargs):  # type: ignore[no-untyped-def]
        calls.append({"provider": provider, "api_key": api_key})
        return [{"id": "gpt-x", "name": "GPT X", "free": None, "context_length": None}]

    monkeypatch.setattr("app.routes.ai_providers.fetch_model_catalog", fake_catalog)
    res = approved_client.post(
        "/api/v1/ai/providers/openai/models/preview",
        json={"api_key": "sk-preview-secret"},
        headers=CSRF,
    )
    assert res.status_code == 200
    assert res.json()["items"][0]["id"] == "gpt-x"
    assert calls == [{"provider": "openai", "api_key": "sk-preview-secret"}]
    assert "sk-preview-secret" not in res.text
    with session_factory() as session:
        assert session.scalars(select(UserAIProvider)).all() == []


def test_preview_requires_csrf_and_key(approved_client: TestClient) -> None:
    no_csrf = approved_client.post(
        "/api/v1/ai/providers/openai/models/preview", json={"api_key": "sk-preview-secret"}
    )
    assert no_csrf.status_code == 403
    no_key = approved_client.post(
        "/api/v1/ai/providers/openai/models/preview", json={}, headers=CSRF
    )
    assert no_key.status_code == 422
    assert "API key" in no_key.json()["detail"]


def test_validate_reports_rejected_key_clearly(
    approved_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def rejected(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise ProviderHTTPError("anthropic", 401)

    monkeypatch.setattr("app.routes.ai_providers.fetch_model_catalog", rejected)
    saved = approved_client.put(
        "/api/v1/ai/providers/anthropic",
        headers=CSRF,
        json={"provider": "anthropic", "api_key": "sk-ant-bad-key", "selected_model": "claude-x"},
    )
    assert saved.status_code == 200
    assert saved.json()["label"] == "Anthropic (Claude)"
    res = approved_client.post("/api/v1/ai/providers/anthropic/validate", headers=CSRF)
    assert res.status_code == 422
    assert "rejected the API key" in res.json()["detail"]
    listed = approved_client.get("/api/v1/ai/providers").json()["items"]
    assert listed[0]["last_validation_status"] == "invalid_credentials"
    assert "sk-ant-bad-key" not in json.dumps(listed)


def test_hosted_providers_reject_custom_base_url(approved_client: TestClient) -> None:
    res = approved_client.put(
        "/api/v1/ai/providers/openai",
        headers=CSRF,
        json={
            "provider": "openai",
            "api_key": "sk-test-key-123",
            "base_url": "https://169.254.169.254",
            "selected_model": "m",
        },
    )
    assert res.status_code == 422


def test_unknown_provider_is_rejected(approved_client: TestClient) -> None:
    res = approved_client.put(
        "/api/v1/ai/providers/evilcorp",
        headers=CSRF,
        json={"provider": "evilcorp", "api_key": "k" * 10, "selected_model": "m"},
    )
    assert res.status_code == 422


def test_provider_adapters_module_has_no_user_url_for_hosted_kinds() -> None:
    # Guards against someone adding a configurable base_url for a hosted provider.
    assert all(
        spec.base_url is None or spec.base_url.startswith("https://")
        for spec in provider_adapters.PROVIDERS.values()
    )


def test_freellmapi_catalog_preserves_explicit_free_metadata():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "model/free", "free": True},
                    {"id": "model/paid", "free": False},
                    {"id": "model/unknown"},
                ]
            },
        )

    items = _run(
        fetch_model_catalog(
            "freellmapi",
            api_key="gateway-key",
            base_url="https://gateway.example.com/v1",
            transport=httpx.MockTransport(handler),
        )
    )
    assert [item["free"] for item in items] == [True, False, None]
