import pytest
from fastapi import HTTPException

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
