import asyncio
import json
from dataclasses import replace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app import provider_security
from app.agent_profile_store import UserAgentProfile
from app.ai_provider_store import UserAIProvider
from app.auth import require_user
from app.crypto import TokenCipher
from app.main import app
from app.models import User
from app.routes.ai_providers import _validate_base_url


def test_ai_execution_status_reports_explicit_mode(
    api_client,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with session_factory() as session:
        user = User(github_user_id=91991, github_login="mode-user", access_status="approved")
        session.add(user)
        session.commit()
        session.refresh(user)

    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: user)
    current = app.state.settings
    try:
        app.state.settings = replace(current, execution_mode="FREE_MODE")
        free_status = api_client.get("/api/v1/ai/providers/status")
        assert free_status.status_code == 200
        assert free_status.json() == {"execution_mode": "FREE_MODE", "enabled": False}

        app.state.settings = replace(current, execution_mode="AI_MODE")
        ai_status = api_client.get("/api/v1/ai/providers/status")
        assert ai_status.status_code == 200
        assert ai_status.json() == {"execution_mode": "AI_MODE", "enabled": True}
    finally:
        app.state.settings = current
        app.dependency_overrides.pop(require_user, None)


def test_openrouter_rejects_custom_base_url() -> None:
    with pytest.raises(HTTPException) as exc:
        _validate_base_url("openrouter", "https://example.com")
    assert exc.value.status_code == 422


def test_ollama_requires_https() -> None:
    with pytest.raises(HTTPException) as exc:
        _validate_base_url("ollama", "http://ollama.example.com")
    assert exc.value.status_code == 422


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:11434",
        "https://10.0.0.5:11434",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]:11434",
    ],
)
def test_ollama_rejects_non_public_ip_addresses(url: str) -> None:
    with pytest.raises(HTTPException) as exc:
        _validate_base_url("ollama", url)
    assert exc.value.status_code == 422


def test_ollama_rejects_userinfo_and_query_parameters() -> None:
    with pytest.raises(HTTPException):
        _validate_base_url("ollama", "https://user:pass@ollama.example.com")
    with pytest.raises(HTTPException):
        _validate_base_url("ollama", "https://ollama.example.com?token=secret")


def test_openrouter_fixed_endpoint_is_valid() -> None:
    assert _validate_base_url("openrouter", None) is None


def test_ollama_dns_rebinding_is_rechecked_before_each_provider_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    public = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("8.8.8.8", 443),
        )
    ]
    private = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("127.0.0.1", 443),
        )
    ]
    answers = iter([public, private])
    monkeypatch.setattr(
        provider_security, "_resolve_hostname", lambda *args, **kwargs: next(answers)
    )

    # Save-time validation passes, but the second resolution before use must fail.
    assert (
        _validate_base_url("ollama", "https://ollama.example.com") == "https://ollama.example.com"
    )
    with pytest.raises(HTTPException) as exc:
        _validate_base_url("ollama", "https://ollama.example.com")
    assert exc.value.status_code == 422


def test_provider_priority_must_be_bounded() -> None:
    from app.routes.ai_providers import ProviderUpsert

    with pytest.raises(ValidationError):
        ProviderUpsert(
            provider="openrouter",
            api_key="sk-or-test-key",
            selected_model="provider/model",
            priority=1001,
        )


def test_provider_crud_is_user_scoped_and_secrets_are_never_returned(
    api_client,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with session_factory() as session:
        alice = User(github_user_id=91001, github_login="alice", access_status="approved")
        bob = User(github_user_id=91002, github_login="bob", access_status="approved")
        session.add_all([alice, bob])
        session.commit()
        session.refresh(alice)
        session.refresh(bob)

    active = {"user": alice}
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: active["user"])
    cipher = TokenCipher((Fernet.generate_key().decode(),))
    monkeypatch.setattr(app.state, "token_cipher", cipher, raising=False)
    csrf = {"X-Requested-With": "oss-contributor-ai"}
    alice_key = "sk-or-alice-secret-key"

    saved = api_client.put(
        "/api/v1/ai/providers/openrouter",
        headers=csrf,
        json={
            "provider": "openrouter",
            "api_key": alice_key,
            "selected_model": "openai/gpt-4o-mini",
            "priority": 5,
            "enabled": True,
        },
    )
    assert saved.status_code == 200
    assert alice_key not in saved.text
    assert "encrypted_api_key" not in saved.text
    assert saved.json()["priority"] == 5

    with session_factory() as session:
        alice_row = session.scalar(select(UserAIProvider).where(UserAIProvider.user_id == alice.id))
        assert alice_row is not None
        assert alice_row.encrypted_api_key != alice_key
        assert cipher.decrypt(alice_row.encrypted_api_key) == alice_key
        assert alice_row.priority == 5

    active["user"] = bob
    assert api_client.get("/api/v1/ai/providers").json()["items"] == []
    bob_key = "sk-or-bob-secret-key"
    bob_saved = api_client.put(
        "/api/v1/ai/providers/openrouter",
        headers=csrf,
        json={
            "provider": "openrouter",
            "api_key": bob_key,
            "selected_model": "openai/gpt-4o-mini",
            "priority": 100,
            "enabled": True,
        },
    )
    assert bob_saved.status_code == 200
    assert bob_key not in bob_saved.text

    bob_deleted = api_client.delete("/api/v1/ai/providers/openrouter", headers=csrf)
    assert bob_deleted.status_code == 204
    active["user"] = alice
    alice_items = api_client.get("/api/v1/ai/providers").json()["items"]
    assert len(alice_items) == 1
    assert alice_items[0]["key_hint"] == alice_key[-4:]
    assert alice_key not in str(alice_items)
    assert bob_key not in str(alice_items)


def test_openrouter_catalog_and_selected_model_validation_are_provider_scoped(
    api_client,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    from app import provider_adapters

    with session_factory() as session:
        user = User(github_user_id=91003, github_login="catalog-user", access_status="approved")
        session.add(user)
        session.commit()
        session.refresh(user)

    active = {"user": user}
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: active["user"])
    cipher = TokenCipher((Fernet.generate_key().decode(),))
    monkeypatch.setattr(app.state, "token_cipher", cipher, raising=False)

    catalog_payload = {
        "data": [
            {
                "id": "provider/model-test",
                "name": "Model Test",
                "pricing": {"prompt": "0", "completion": "0"},
                "context_length": 8192,
            }
        ]
    }

    class FakeResponse:
        content = json.dumps(catalog_payload).encode()
        status_code = 200
        is_error = False

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return catalog_payload

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args) -> None:
            return None

        async def get(self, url: str, headers=None):
            assert url == "https://openrouter.ai/api/v1/models"
            assert headers and headers["Authorization"].startswith("Bearer ")
            return FakeResponse()

    monkeypatch.setattr(provider_adapters.httpx, "AsyncClient", FakeAsyncClient)
    csrf = {"X-Requested-With": "oss-contributor-ai"}
    saved = api_client.put(
        "/api/v1/ai/providers/openrouter",
        headers=csrf,
        json={
            "provider": "openrouter",
            "api_key": "sk-or-catalog-secret",
            "selected_model": "provider/model-test",
            "enabled": True,
        },
    )
    assert saved.status_code == 200

    catalog = api_client.get("/api/v1/ai/providers/openrouter/models")
    assert catalog.status_code == 200
    assert catalog.json()["items"] == [
        {
            "id": "provider/model-test",
            "name": "Model Test",
            "free": True,
            "context_length": 8192,
        }
    ]
    validated = api_client.post("/api/v1/ai/providers/openrouter/validate", headers=csrf)
    assert validated.status_code == 200
    assert validated.json()["last_validation_status"] == "valid"
    with session_factory() as session:
        coding_profile = (
            session.query(UserAgentProfile).filter_by(user_id=user.id, role="coding").one()
        )
        assert coding_profile.enabled is True
        assert coding_profile.provider == "openrouter"
        assert coding_profile.model == "provider/model-test"
        assert coding_profile.allowed_tools == ["repository.read", "sandbox.write"]
        assert coding_profile.fallback_enabled is True

    api_client.put(
        "/api/v1/ai/providers/openrouter",
        headers=csrf,
        json={
            "provider": "openrouter",
            "selected_model": "provider/not-in-catalog",
            "enabled": True,
        },
    )
    invalid = api_client.post("/api/v1/ai/providers/openrouter/validate", headers=csrf)
    assert invalid.status_code == 422
    assert "not present" in invalid.json()["detail"]


def test_freellmapi_registry_and_public_v1_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:

    from app.provider_adapters import get_spec, public_registry

    public = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("8.8.8.8", 443),
        )
    ]
    monkeypatch.setattr(provider_security, "_resolve_hostname", lambda *args, **kwargs: public)

    assert get_spec("freellmapi").kind == "openai_compatible"
    assert any(item["id"] == "freellmapi" for item in public_registry())
    assert (
        _validate_base_url("freellmapi", "https://gateway.example.com/v1")
        == "https://gateway.example.com/v1"
    )


@pytest.mark.parametrize(
    "url",
    [
        "http://gateway.example.com/v1",
        "https://127.0.0.1/v1",
        "https://10.0.0.8/v1",
        "https://169.254.169.254/v1",
        "https://user:pass@gateway.example.com/v1",
        "https://gateway.example.com/v1?token=secret",
        "https://gateway.example.com/v2",
    ],
)
def test_freellmapi_rejects_unsafe_or_invalid_gateway_urls(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:

    public = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("8.8.8.8", 443),
        )
    ]
    monkeypatch.setattr(provider_security, "_resolve_hostname", lambda *args, **kwargs: public)
    with pytest.raises(HTTPException) as exc:
        _validate_base_url("freellmapi", url)
    assert exc.value.status_code == 422


def test_freellmapi_completion_uses_validated_gateway_and_extracts_usage() -> None:
    import asyncio

    import httpx

    from app.provider_adapters import OpenAICompatibleModelProvider

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"X-Routed-Via": "openrouter"},
            json={
                "model": "vendor/model-served",
                "choices": [{"message": {"content": '{"plan": "gateway"}'}}],
                "usage": {
                    "prompt_tokens": 11,
                    "completion_tokens": 5,
                    "total_tokens": 16,
                    "cost": 0,
                },
            },
        )

    adapter = OpenAICompatibleModelProvider(
        provider="freellmapi",
        api_key="gateway-user-key",
        model_name="auto",
        timeout_seconds=5,
        base_url_override="https://gateway.example.com/v1",
        transport=httpx.MockTransport(handler),
    )
    output = asyncio.run(adapter.generate_plan_json(system_prompt="Plan", user_payload={"x": 1}))

    assert output == {"plan": "gateway"}
    assert str(seen[0].url) == "https://gateway.example.com/v1/chat/completions"
    assert seen[0].headers["Authorization"] == "Bearer gateway-user-key"
    assert adapter.last_usage["total_tokens"] == 16
    assert adapter.last_usage["prompt_tokens_reported"] is True
    assert adapter.last_usage["completion_tokens_reported"] is True
    assert adapter.last_usage["total_tokens_reported"] is True
    assert adapter.last_usage["served_model"] == "vendor/model-served"
    assert adapter.last_usage["routed_via"] == "openrouter"
    assert adapter.last_usage["cost_reported"] is True
    assert adapter.last_usage["cost_usd"] == 0.0


def test_freellmapi_model_catalog_uses_gateway_models_endpoint() -> None:
    import asyncio

    import httpx

    from app.provider_adapters import fetch_model_catalog

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "auto"}, {"id": "vendor/model-a"}]})

    catalog = asyncio.run(
        fetch_model_catalog(
            "freellmapi",
            api_key="gateway-user-key",
            base_url="https://gateway.example.com/v1",
            transport=httpx.MockTransport(handler),
        )
    )

    assert [item["id"] for item in catalog] == ["auto", "vendor/model-a"]
    assert str(seen[0].url) == "https://gateway.example.com/v1/models"
    assert seen[0].headers["Authorization"] == "Bearer gateway-user-key"


def test_freellmapi_router_loads_the_users_validated_gateway_only(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:

    from app.model_router import load_user_model_targets

    public = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("8.8.8.8", 443),
        )
    ]
    monkeypatch.setattr(provider_security, "_resolve_hostname", lambda *args, **kwargs: public)
    cipher = TokenCipher((Fernet.generate_key().decode(),))

    with session_factory() as session:
        user = User(github_user_id=91992, github_login="gateway-owner", access_status="approved")
        session.add(user)
        session.flush()
        session.add(
            UserAIProvider(
                user_id=user.id,
                provider="freellmapi",
                encrypted_api_key=cipher.encrypt("user-owned-gateway-key"),
                base_url="https://gateway.example.com/v1",
                selected_model="auto",
                enabled=True,
                priority=10,
                last_validation_status="valid",
            )
        )
        session.commit()
        targets = load_user_model_targets(session, user_id=user.id, cipher=cipher)

    assert len(targets) == 1
    assert targets[0].provider == "freellmapi"
    assert targets[0].model == "auto"
    assert targets[0].adapter._base_url == "https://gateway.example.com/v1"
    assert targets[0].adapter._api_key == "user-owned-gateway-key"


def test_freellmapi_model_preview_uses_user_gateway_endpoint(
    api_client,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    import httpx

    from app.main import app

    user = User(github_user_id=91993, github_login="freellmapi-preview", access_status="approved")
    with session_factory() as session:
        session.add(user)
        session.commit()
        session.refresh(user)

    public = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("8.8.8.8", 443),
        )
    ]
    monkeypatch.setattr(provider_security, "_resolve_hostname", lambda *args, **kwargs: public)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": "auto"}, {"id": "provider/model"}]})

    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: user)
    monkeypatch.setattr(
        app.state, "model_http_transport", httpx.MockTransport(handler), raising=False
    )
    response = api_client.post(
        "/api/v1/ai/providers/freellmapi/models/preview",
        headers={"X-Requested-With": "oss-contributor-ai"},
        json={
            "api_key": "gateway-preview-key",
            "base_url": "https://gateway.example.com/v1",
        },
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == ["auto", "provider/model"]
    assert str(seen[0].url) == "https://gateway.example.com/v1/models"
    assert seen[0].headers["Authorization"] == "Bearer gateway-preview-key"


def test_free_gateway_is_automatically_selected_without_agent_profile(
    session_factory, monkeypatch: pytest.MonkeyPatch
) -> None:

    import httpx

    from app.model_router import load_agent_model_targets

    public = [
        (
            provider_security.socket.AF_INET,
            provider_security.socket.SOCK_STREAM,
            6,
            "",
            ("8.8.8.8", 443),
        )
    ]
    monkeypatch.setattr(provider_security, "_resolve_hostname", lambda *args, **kwargs: public)
    cipher = TokenCipher((Fernet.generate_key().decode(),))
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "free/fast", "free": True},
                    {"id": "paid/premium", "free": False},
                    {"id": "unknown/price"},
                ]
            },
        )

    with session_factory() as session:
        user = User(
            github_user_id=91994,
            github_login="free-first-agent",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        session.add(
            UserAIProvider(
                user_id=user.id,
                provider="freellmapi",
                encrypted_api_key=cipher.encrypt("user-owned-gateway-key"),
                base_url="https://gateway.example.com/v1",
                selected_model="free/fast",
                enabled=True,
                priority=10,
                last_validation_status="valid",
            )
        )
        session.commit()
        targets = asyncio.run(
            load_agent_model_targets(
                session,
                user_id=user.id,
                cipher=cipher,
                agent_role="coding",
                primary_provider=None,
                primary_model=None,
                fallback_enabled=False,
                transport=httpx.MockTransport(handler),
            )
        )

    assert [(target.provider, target.model) for target in targets] == [("freellmapi", "free/fast")]
    assert str(seen[0].url) == "https://gateway.example.com/v1/models"
    assert seen[0].headers["Authorization"] == "Bearer user-owned-gateway-key"



def test_provider_diagnostics_live_checks_only_the_signed_in_users_gateway(
    api_client,
    session_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import provider_adapters
    from app.provider_adapters import ProviderHTTPError

    with session_factory() as session:
        user = User(
            github_user_id=91992,
            github_login="diagnostic-user",
            access_status="approved",
        )
        session.add(user)
        session.commit()
        session.refresh(user)

    cipher = TokenCipher((Fernet.generate_key().decode(),))
    monkeypatch.setattr(app.state, "token_cipher", cipher, raising=False)
    monkeypatch.setitem(app.dependency_overrides, require_user, lambda: user)
    current_settings = app.state.settings
    app.state.settings = replace(current_settings, execution_mode="AI_MODE")
    monkeypatch.setattr(
        provider_security,
        "_resolve_hostname",
        lambda *args, **kwargs: [
            (
                provider_security.socket.AF_INET,
                provider_security.socket.SOCK_STREAM,
                6,
                "",
                ("8.8.8.8", 443),
            )
        ],
    )
    failure = {"enabled": False}

    async def fake_catalog(provider, *, api_key, base_url, transport=None):
        assert provider == "freellmapi"
        assert api_key == "user-only-gateway-secret"
        assert base_url == "https://gateway.example.com/v1"
        if failure["enabled"]:
            raise ProviderHTTPError("freellmapi", 401)
        return [{"id": "free/model-1", "name": "Free Model", "free": True}]

    monkeypatch.setattr(provider_adapters, "fetch_model_catalog", fake_catalog)
    # ai_providers imports the adapter function directly.
    monkeypatch.setattr("app.routes.ai_providers.fetch_model_catalog", fake_catalog)

    try:
        with session_factory() as session:
            session.add(
                UserAIProvider(
                    user_id=user.id,
                    provider="freellmapi",
                    encrypted_api_key=cipher.encrypt("user-only-gateway-secret"),
                    base_url="https://gateway.example.com/v1",
                    selected_model="free/model-1",
                    priority=0,
                    enabled=True,
                    last_validation_status="not_tested",
                )
            )
            session.commit()

        healthy = api_client.get("/api/v1/ai/providers/diagnostics")
        assert healthy.status_code == 200
        healthy_payload = healthy.json()
        assert healthy_payload["status"] == "ok"
        assert healthy_payload["items"][0]["code"] == "AI_PROVIDER_HEALTHY"
        assert "user-only-gateway-secret" not in healthy.text
        assert "https://gateway.example.com/v1" not in healthy.text

        failure["enabled"] = True
        rejected = api_client.get("/api/v1/ai/providers/diagnostics")
        assert rejected.status_code == 200
        assert rejected.json()["items"][0]["code"] == "AI_PROVIDER_AUTH_REJECTED"
        assert "user-only-gateway-secret" not in rejected.text
    finally:
        app.state.settings = current_settings
        app.dependency_overrides.pop(require_user, None)
