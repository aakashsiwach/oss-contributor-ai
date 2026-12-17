"""Tests for Vercel Sandbox provider, Hobby quotas, /ready probe, rate limits, and adversarial cases."""

import uuid
from dataclasses import replace

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app import main as app_main
from app.config import RateLimitSettings, SandboxSettings
from app.auth import SESSION_COOKIE, create_session
from app.main import create_app
from app.models import SandboxUsageLedger, User
from tests.conftest import FakeGitHub, FakeOSV
from tests.test_coding_agent import VALID_DIFF, _create_planned_task
from tests.test_tasks_api import _seed_context


def test_ready_endpoint_and_rate_limiting(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    res = api_client.get("/ready")
    assert res.status_code == 200
    body = res.json()
    assert body["service"] == "oss-contributor-api"
    assert body["database"]["status"] == "ok"
    assert body["status"] == "degraded"  # SANDBOX_RUNNER_URL unset in fixture default

    # Simulate configured Vercel sandbox -> ready
    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_sf = api_client.app.state.session_factory  # type: ignore[attr-defined]

    class HealthySandbox:
        async def check_health(self):
            return {
                "status": "ok",
                "provider": "vercel-sandbox",
                "credentials_configured": True,
            }

    monkeypatch.setattr(
        app_main,
        "select_sandbox_provider",
        lambda *args, **kwargs: HealthySandbox(),
    )
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            auth=replace(
                current.auth,
                auth_required=True,
                client_id="test-client",
                client_secret="test-secret",
                redirect_uri="https://example.test/callback",
                frontend_url="https://example.test",
                token_encryption_keys=(Fernet.generate_key().decode(),),
            ),
            worker_trigger_token="test-worker-hook-token",
            sandbox=SandboxSettings(
                runner_url="https://oss-contributor-ai.vercel.app/vercel-sandbox",
                runner_token="runner-secret",
            ),
            rate_limit=RateLimitSettings(
                enabled=True, read_per_minute=2, write_per_minute=2, heavy_per_minute=2
            ),
        )
        res_ready = api_client.get("/ready")
        assert res_ready.status_code == 200
        ready_json = res_ready.json()
        assert ready_json["status"] == "ready"
        assert ready_json["sandbox_provider"] == "vercel"
        assert ready_json["sandbox_configured"] is True
        assert ready_json["redis"]["status"] == "unconfigured"

        # Health/ready probes remain exempt from rate limits even after multiple calls
        assert api_client.get("/health").status_code == 200
        assert api_client.get("/ready").status_code == 200
        assert api_client.get("/ready").status_code == 200

        # Non-exempt read endpoint hits 429 on the 3rd authenticated request.
        # AUTH_REQUIRED is deliberately enabled above, so exercise the real portal
        # access gate instead of accidentally testing only the rate limiter.
        with prev_sf() as session:
            user = User(
                github_user_id=9_900_000 + uuid.uuid4().int % 90_000,
                github_login="readiness-rate-limit",
                access_status="approved",
            )
            session.add(user)
            session.flush()
            session_cookie = create_session(session, user, 3600)
            session.commit()
        cookies = {SESSION_COOKIE: session_cookie}
        r1 = api_client.get("/api/v1/opportunities", cookies=cookies)
        assert r1.status_code == 200
        assert r1.headers.get("X-RateLimit-Limit") == "2"
        r2 = api_client.get("/api/v1/opportunities", cookies=cookies)
        assert r2.status_code == 200
        r3 = api_client.get("/api/v1/opportunities", cookies=cookies)
        assert r3.status_code == 429
        assert int(r3.headers["Retry-After"]) >= 1
        assert r3.headers["X-RateLimit-Remaining"] == "0"

        # Simulate DB failure on /ready -> 503 not_ready
        def broken_sf():
            class _Broken:
                def __enter__(self):
                    raise OperationalError("SELECT 1", {}, Exception("down"))

                def __exit__(self, *args):
                    return False

            return _Broken()

        api_client.app.state.session_factory = broken_sf  # type: ignore[attr-defined]
        down = api_client.get("/ready")
        assert down.status_code == 503
        assert down.json()["status"] == "not_ready"
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.session_factory = prev_sf  # type: ignore[attr-defined]


def test_vercel_sandbox_provider_async_polling_telemetry_and_quota(
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)
    poll_count = 0
    seen_urls: list[str] = []

    def vercel_runner_dispatch(request: httpx.Request) -> httpx.Response:
        nonlocal poll_count
        seen_urls.append(f"{request.method} {request.url.path}")
        path = request.url.path
        if request.method == "POST" and path == "/api/v1/sandbox/agent-runs":
            return httpx.Response(200, json={"run_id": "run-v1", "status": "completed"})
        if request.method == "GET" and path == "/api/v1/sandbox/agent-runs/run-v1/result":
            return httpx.Response(
                200,
                json={
                    "run_id": "run-v1",
                    "diff_text": VALID_DIFF,
                    "used_tokens": 450,
                    "used_seconds": 5,
                    "used_cost_usd": 0.01,
                    "events": [],
                },
            )
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes":
            return httpx.Response(
                201,
                json={
                    "sandboxName": "oss-sbx-1",
                    "status": "running",
                    "telemetry": {"vcpus": 1, "memoryMb": 2048},
                },
            )
        if path == "/vercel-sandbox/sandboxes/oss-sbx-1/files":
            return httpx.Response(200, json={"files": {}})
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes/oss-sbx-1/commands":
            return httpx.Response(
                202,
                json={"sandboxName": "oss-sbx-1", "cmdId": "cmd-1", "status": "running"},
            )
        if request.method == "GET" and path == "/vercel-sandbox/sandboxes/oss-sbx-1/commands/cmd-1":
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(
                    200,
                    json={
                        "sandboxName": "oss-sbx-1",
                        "cmdId": "cmd-1",
                        "status": "running",
                        "exitCode": None,
                        "durationMs": 0,
                        "stdout": "",
                        "stderr": "",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "sandboxName": "oss-sbx-1",
                    "cmdId": "cmd-1",
                    "status": "completed",
                    "exitCode": 0,
                    "durationMs": 1400,
                    "stdout": "PASS " + ("x" * 9000),  # oversized logs truncated safely
                    "stderr": "",
                    "truncated": False,
                    "telemetry": {
                        "vcpus": 1,
                        "memoryMb": 2048,
                        "activeCpuUsageMs": 1200,
                    },
                },
            )
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes/oss-sbx-1/stop":
            return httpx.Response(
                200,
                json={"sandboxName": "oss-sbx-1", "status": "stopped", "cleanupVerified": True},
            )
        return httpx.Response(404)

    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            sandbox=SandboxSettings(
                runner_url="https://oss-contributor-ai.vercel.app/vercel-sandbox",
                runner_token="runner-secret",
                provider="vercel",
                monthly_cpu_limit_ms=1000,  # trip circuit breaker cleanly after first 1200ms run
                poll_interval_seconds=0.05,
                max_poll_seconds=5.0,
            ),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(vercel_runner_dispatch)
        )

        assert api_client.post(f"/api/v1/tasks/{task_id}/execute", json={}).status_code == 200
        val = api_client.post(f"/api/v1/tasks/{task_id}/validate")
        assert val.status_code == 200
        data = val.json()
        assert data["state"] == "awaiting_review"
        assert data["validation_results"]["overall_status"] == "passed"
        assert data["validation_results"]["cleanup_verified"] is True
        assert data["validation_results"]["resource_usage"]["cpu_ms"] == 1200
        assert "/vercel-sandbox/sandboxes/oss-sbx-1/stop" in [u.split()[1] for u in seen_urls]
        assert poll_count >= 2

        # Verify workspace logs truncated <= 8000 chars and ledger recorded usage
        ws_items = api_client.get("/api/v1/sandbox/workspaces", params={"task_id": task_id}).json()[
            "items"
        ]
        assert ws_items[0]["runtime_profile"] == "vercel-sandbox"
        assert len(ws_items[0]["logs_excerpt"]) <= 8000

        with api_client.app.state.session_factory() as db_session:  # type: ignore[attr-defined]
            rows = list(db_session.scalars(select(SandboxUsageLedger)))
            assert len(rows) == 1
            assert rows[0].active_cpu_ms == 1200
            assert rows[0].telemetry_source == "provider_reported"

        quota = api_client.get("/api/v1/sandbox/quota")
        assert quota.status_code == 200
        q_json = quota.json()
        assert q_json["circuit_breaker_tripped"] is True
        assert q_json["used_cpu_ms"] == 1200
        assert q_json["provider"] == "vercel"

        # Reject first task so second task on the same issue can be planned, then hits 429 quota
        assert (
            api_client.post(
                f"/api/v1/tasks/{task_id}/reject", json={"comment": "close first"}
            ).status_code
            == 200
        )
        t2_id = _create_planned_task(api_client, fake_github, fake_osv)
        blocked = api_client.post(f"/api/v1/tasks/{t2_id}/execute", json={})
        assert blocked.status_code == 429
        assert "circuit breaker" in blocked.json()["detail"].lower()
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_vercel_sandbox_cancels_timed_out_command_and_cleans_up(
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)
    cancelled_calls = 0
    stopped_calls = 0

    def timeout_dispatch(request: httpx.Request) -> httpx.Response:
        nonlocal cancelled_calls, stopped_calls
        path = request.url.path
        if request.method == "POST" and path == "/api/v1/sandbox/agent-runs":
            return httpx.Response(200, json={"run_id": "run-to", "status": "completed"})
        if request.method == "GET" and path == "/api/v1/sandbox/agent-runs/run-to/result":
            return httpx.Response(
                200,
                json={
                    "run_id": "run-to",
                    "diff_text": VALID_DIFF,
                    "used_tokens": 200,
                    "used_seconds": 3,
                    "used_cost_usd": 0.0,
                    "events": [],
                },
            )
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes":
            return httpx.Response(201, json={"sandboxName": "oss-sbx-to", "status": "running"})
        if path == "/vercel-sandbox/sandboxes/oss-sbx-to/files":
            return httpx.Response(200, json={"files": {}})
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes/oss-sbx-to/commands":
            return httpx.Response(
                202, json={"sandboxName": "oss-sbx-to", "cmdId": "cmd-hang", "status": "running"}
            )
        if (
            request.method == "GET"
            and path == "/vercel-sandbox/sandboxes/oss-sbx-to/commands/cmd-hang"
        ):
            return httpx.Response(
                200,
                json={
                    "sandboxName": "oss-sbx-to",
                    "cmdId": "cmd-hang",
                    "status": "running",
                    "exitCode": None,
                },
            )
        if (
            request.method == "POST"
            and path == "/vercel-sandbox/sandboxes/oss-sbx-to/commands/cmd-hang"
        ):
            cancelled_calls += 1
            return httpx.Response(200, json={"status": "cancelled"})
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes/oss-sbx-to/stop":
            stopped_calls += 1
            return httpx.Response(200, json={"cleanupVerified": True})
        return httpx.Response(404)

    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            sandbox=SandboxSettings(
                runner_url="https://oss-contributor-ai.vercel.app",
                runner_token="tok",
                provider="vercel",
                poll_interval_seconds=0.05,
                max_poll_seconds=0.1,
            ),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(timeout_dispatch)
        )
        assert api_client.post(f"/api/v1/tasks/{task_id}/execute", json={}).status_code == 200
        val = api_client.post(f"/api/v1/tasks/{task_id}/validate")
        assert val.status_code == 200
        report = val.json()["validation_results"]
        assert report["overall_status"] == "failed"
        assert report["cleanup_verified"] is True
        assert report["checks"][0]["exit_code"] == 124
        assert cancelled_calls >= 1
        assert stopped_calls == 1
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_app_boots_cleanly_with_rate_limit_middleware() -> None:
    fresh = create_app()
    with TestClient(fresh) as c:
        assert c.get("/health").status_code == 200


def test_patch_validation_rejects_symlinks_executables_oversized_and_empty_edits() -> None:
    from app.coding_agent import ScopeViolationError, parse_and_validate_patch

    symlink_diff = (
        "diff --git a/link b/link\nnew file mode 120000\n--- /dev/null\n+++ b/link\n+/etc/passwd\n"
    )
    with pytest.raises(ScopeViolationError, match="Symbolic link"):
        parse_and_validate_patch(symlink_diff, allowed_paths=["link"])

    exec_diff = (
        "diff --git a/run.sh b/run.sh\n"
        "new file mode 100755\n"
        "--- /dev/null\n"
        "+++ b/run.sh\n"
        "+echo hi\n"
    )
    with pytest.raises(ScopeViolationError, match="Executable file permission"):
        parse_and_validate_patch(exec_diff, allowed_paths=["run.sh"])

    empty_hunk_diff = "--- a/src/index.ts\n+++ b/src/index.ts\n"
    with pytest.raises(ScopeViolationError, match="no content edits"):
        parse_and_validate_patch(empty_hunk_diff, allowed_paths=["src/index.ts"])

    oversized_diff = "--- a/src/index.ts\n+++ b/src/index.ts\n+" + ("a" * 270_000) + "\n"
    with pytest.raises(ScopeViolationError, match="256 KiB"):
        parse_and_validate_patch(oversized_diff, allowed_paths=["src/index.ts"])


def test_secret_redaction_and_free_tier_mode_caps(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import load_sandbox_settings
    from app.validation_engine import redact_secrets

    sample = (
        "Authorization: Bearer super_secret_token_value_123456\n"
        "LEAK=ghp_" + ("X" * 36) + "\nKEY=AIza" + ("Y" * 35)
    )
    cleaned = redact_secrets(sample)
    assert "super_secret_token_value" not in cleaned
    assert "ghp_" not in cleaned
    assert "AIza" not in cleaned
    assert "[REDACTED]" in cleaned

    monkeypatch.setenv("FREE_TIER_MODE", "true")
    monkeypatch.setenv("SANDBOX_MONTHLY_CPU_LIMIT_MS", "18000000")
    monkeypatch.setenv("SANDBOX_MAX_CONCURRENT", "10")
    cfg = load_sandbox_settings()
    assert cfg.free_tier_mode is True
    assert cfg.monthly_cpu_limit_ms == 14_400_000
    assert cfg.max_concurrent_sandboxes == 2


def test_retention_preserves_approvals_and_reconciles_stale_workspaces(
    db_session,
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.models import (
        BackgroundJob,
        ContributionTask,
        SandboxWorkspace,
        TaskApproval,
    )
    from app.sandbox_manager import reconcile_stale_workspaces
    from app.worker import _run_retention_cleanup

    ctx_id = _seed_context(api_client, fake_github, fake_osv)
    t_approved = api_client.post(
        "/api/v1/tasks",
        json={
            "context_id": ctx_id,
            "github_url": "https://github.com/example/demo/issues/42",
            "title": "Approved historical task",
        },
    ).json()["id"]

    with api_client.app.state.session_factory() as s:  # type: ignore[attr-defined]
        old_time = datetime.now(UTC) - timedelta(days=120)
        row = s.get(ContributionTask, uuid.UUID(t_approved))
        assert row is not None
        row.state = "completed"
        row.updated_at = old_time
        approval = TaskApproval(
            task_id=row.id,
            decision="approved",
            patch_sha256="a" * 64,
            actor="user:test",
        )
        s.add(approval)
        stale_ws = SandboxWorkspace(
            task_id=row.id,
            repository_full_name="example/demo",
            pinned_commit_sha="a" * 40,
            status="running",
            cleanup_status="pending",
            started_at=old_time,
        )
        s.add(stale_ws)
        s.commit()

        recovered = reconcile_stale_workspaces(s, max_age_seconds=1800)
        assert recovered == 1
        s.refresh(stale_ws)
        assert stale_ws.status == "failed"
        assert stale_ws.cleanup_status == "cleanup_unknown"

        dummy_job = BackgroundJob(job_type="retention_cleanup", payload={})
        summary = _run_retention_cleanup(s, dummy_job)
        assert summary["deleted_tasks"] == 0  # Protected because approval exists!
        assert s.get(ContributionTask, row.id) is not None


def test_vercel_sandbox_coding_agent_executes_with_configured_llm_provider(
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import ModelSettings

    task_id = _create_planned_task(api_client, fake_github, fake_osv)
    seen_paths: list[str] = []

    class FakeLLM:
        name = "openrouter"

        async def generate_plan_json(self, *, system_prompt: str, user_payload: dict) -> dict:
            assert "repository" in user_payload
            return {"diff_text": VALID_DIFF, "summary": "Applied minimal guard."}

    def sbx_dispatch(request: httpx.Request) -> httpx.Response:
        seen_paths.append(f"{request.method} {request.url.path}")
        path = request.url.path
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes":
            return httpx.Response(201, json={"sandboxName": "oss-agent-1", "status": "running"})
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes/oss-agent-1/commands":
            return httpx.Response(202, json={"cmdId": "cmd-apply", "status": "running"})
        if (
            request.method == "GET"
            and path == "/vercel-sandbox/sandboxes/oss-agent-1/commands/cmd-apply"
        ):
            return httpx.Response(
                200,
                json={"cmdId": "cmd-apply", "status": "completed", "exitCode": 0, "durationMs": 50},
            )
        if request.method == "POST" and path == "/vercel-sandbox/sandboxes/oss-agent-1/stop":
            return httpx.Response(200, json={"cleanupVerified": True})
        return httpx.Response(404)

    import app.coding_agent as coding_agent_mod

    monkeypatch.setattr(coding_agent_mod, "select_model_provider", lambda cfg: FakeLLM())
    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            model=ModelSettings(openrouter_api_key="or-fake-key", model_name="test-model"),
            sandbox=SandboxSettings(
                runner_url="https://oss-contributor-ai.vercel.app",
                runner_token="tok",
                provider="vercel",
                poll_interval_seconds=0.05,
            ),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(sbx_dispatch)
        )
        res = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
        assert res.status_code == 200
        assert res.json()["state"] == "validating"
        assert res.json()["run_id"].startswith("vercel-")
        assert "POST /vercel-sandbox/sandboxes/oss-agent-1/stop" in seen_paths
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_sandbox_http_classifies_runner_missing_its_control_plane_token() -> None:
    import asyncio

    from app.sandbox_http import SandboxHttpClient, SandboxUnavailableError

    async def run() -> None:
        def dispatch(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                503,
                json={
                    "detail": "Sandbox control-plane token (SANDBOX_RUNNER_TOKEN) is not configured."
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as transport:
            runner = SandboxHttpClient(
                runner_url="https://sandbox.example.com",
                runner_token="api-side-token",
                timeout_seconds=2,
                http_client=transport,
            )
            with pytest.raises(SandboxUnavailableError) as exc:
                await runner.request("GET", "/health")
            assert exc.value.code == "SANDBOX_RUNNER_TOKEN_MISSING"

    asyncio.run(run())
