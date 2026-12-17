from dataclasses import replace

from fastapi.testclient import TestClient

from app import main as app_main
from app.config import SandboxSettings
from app.main import app
from app.sandbox_http import SandboxUnavailableError

client = TestClient(app)


def test_health_returns_ok() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "oss-contributor-api"}


def test_ready_reports_missing_sandbox_but_supports_oidc_worker_scheduler(
    api_client: TestClient, monkeypatch
):
    settings = replace(
        api_client.app.state.settings,
        database_url=None,
        redis_url=None,
        execution_mode="FREE_MODE",
        sandbox=SandboxSettings(),
        worker_trigger_token=None,
    )
    monkeypatch.setattr(api_client.app.state, "settings", settings)
    monkeypatch.setattr(api_client.app.state, "session_factory", None)

    response = api_client.get("/ready")

    payload = response.json()
    assert response.status_code == 503
    assert payload["status"] == "not_ready"
    assert payload["database"]["code"] == "DATABASE_URL_MISSING"
    assert payload["sandbox"]["code"] == "SANDBOX_URL_MISSING"
    assert payload["ai_provider"]["code"] == "AI_MODE_DISABLED"
    assert payload["webhooks"]["status"] == "ok"
    assert payload["webhooks"]["code"] is None
    assert "GitHub Actions OIDC" in payload["webhooks"]["detail"]


def test_ready_classifies_sandbox_authentication_failure(api_client: TestClient, monkeypatch):
    class UnhealthySandbox:
        async def check_health(self):
            raise SandboxUnavailableError(
                "Runner rejected the bearer token.",
                code="SANDBOX_AUTH_REJECTED",
            )

    base_settings = api_client.app.state.settings
    settings = replace(
        base_settings,
        database_url=None,
        redis_url=None,
        execution_mode="FREE_MODE",
        sandbox=SandboxSettings(
            provider="vercel",
            runner_url="https://sandbox.example.com",
            runner_token="test-only-token",
        ),
        worker_trigger_token="test-only-hook-token",
    )
    monkeypatch.setattr(api_client.app.state, "settings", settings)
    monkeypatch.setattr(
        app_main,
        "select_sandbox_provider",
        lambda *args, **kwargs: UnhealthySandbox(),
    )

    payload = api_client.get("/ready").json()

    assert payload["sandbox"]["status"] == "error"
    assert payload["sandbox"]["code"] == "SANDBOX_AUTH_REJECTED"


def test_ready_distinguishes_runner_from_missing_vercel_credentials(
    api_client: TestClient, monkeypatch
):
    class RunnerWithoutVercelCredentials:
        async def check_health(self):
            return {
                "status": "degraded",
                "provider": "vercel-sandbox",
                "credentials_configured": False,
            }

    settings = replace(
        api_client.app.state.settings,
        database_url=None,
        redis_url=None,
        execution_mode="FREE_MODE",
        sandbox=SandboxSettings(
            runner_url="https://sandbox.example.com",
            runner_token="test-only-token",
        ),
        worker_trigger_token="test-only-hook-token",
    )
    monkeypatch.setattr(api_client.app.state, "settings", settings)
    monkeypatch.setattr(
        app_main,
        "select_sandbox_provider",
        lambda *args, **kwargs: RunnerWithoutVercelCredentials(),
    )

    payload = api_client.get("/ready").json()

    assert payload["sandbox"]["status"] == "error"
    assert payload["sandbox"]["code"] == "SANDBOX_PROVIDER_CREDENTIALS_MISSING"
    assert "VERCEL_OIDC_TOKEN" in payload["sandbox"]["detail"]


def test_ready_warns_when_github_authentication_is_not_required(api_client, monkeypatch):
    settings = replace(
        api_client.app.state.settings,
        database_url=None,
        auth=replace(api_client.app.state.settings.auth, auth_required=False),
    )
    monkeypatch.setattr(api_client.app.state, "settings", settings)
    monkeypatch.setattr(api_client.app.state, "session_factory", None)

    payload = api_client.get("/ready").json()

    assert payload["auth"]["status"] == "degraded"
    assert payload["auth"]["code"] == "AUTHENTICATION_NOT_REQUIRED"
    assert "AUTH_REQUIRED=true" in payload["auth"]["detail"]
