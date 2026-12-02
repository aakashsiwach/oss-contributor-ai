import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select

from app.ai_provider_store import UserAIProvider
from app.auth import require_user
from app.crypto import TokenCipher
from app.main import app
from app.models import User

from app.routes.ai_providers import _validate_base_url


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
    import socket

    public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
    private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    answers = iter([public, private])
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: next(answers))

    # Save-time validation passes, but the second resolution before use must fail.
    assert _validate_base_url("ollama", "https://ollama.example.com") == "https://ollama.example.com"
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
    from app.routes.ai_providers import ProviderUpsert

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
        alice_row = session.scalar(
            select(UserAIProvider).where(UserAIProvider.user_id == alice.id)
        )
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


def test_ollama_dns_rebinding_is_rechecked_before_each_provider_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket

    public = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
    private = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))]
    answers = iter([public, private])
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: next(answers))

    assert _validate_base_url("ollama", "https://ollama.example.com") == "https://ollama.example.com"
    with pytest.raises(HTTPException) as exc:
        _validate_base_url("ollama", "https://ollama.example.com")
    assert exc.value.status_code == 422
