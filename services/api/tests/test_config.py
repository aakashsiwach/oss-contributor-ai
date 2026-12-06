import pytest

from app.config import load_execution_mode, load_settings


def test_execution_mode_defaults_to_free(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXECUTION_MODE", raising=False)
    monkeypatch.delenv("AI_ENABLED", raising=False)

    assert load_execution_mode() == "FREE_MODE"


def test_ai_enabled_legacy_flag_opts_into_ai_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("EXECUTION_MODE", raising=False)
    monkeypatch.setenv("AI_ENABLED", "true")

    assert load_execution_mode() == "AI_MODE"


def test_explicit_execution_mode_takes_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXECUTION_MODE", "FREE_MODE")
    monkeypatch.setenv("AI_ENABLED", "true")

    assert load_execution_mode() == "FREE_MODE"


def test_invalid_execution_mode_fails_closed_to_free(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXECUTION_MODE", "UNKNOWN")

    assert load_execution_mode() == "FREE_MODE"


def test_application_settings_load_without_any_ai_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OLLAMA_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("EXECUTION_MODE", raising=False)
    monkeypatch.delenv("AI_ENABLED", raising=False)

    settings = load_settings()

    assert settings.execution_mode == "FREE_MODE"
    assert settings.model.openrouter_api_key is None
    assert settings.model.ollama_base_url is None
    assert settings.model.model_name == "deterministic-evidence"
