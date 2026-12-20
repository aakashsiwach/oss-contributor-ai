"""Tests for Stage 5 sandbox hardening, egress filtering, secret scanner, and validation engine."""

import asyncio
import sys
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import SandboxSettings
from app.sandbox_http import SandboxHttpClient, SandboxUnavailableError
from app.sandbox_provider import VercelSandboxProvider
from app.validation_engine import evaluate_patch_quality, scan_diff_for_secrets
from tests.conftest import FakeGitHub, FakeOSV
from tests.test_coding_agent import VALID_DIFF, _create_planned_task

SANDBOX_DIR = Path(__file__).resolve().parents[2] / "sandbox"
sys.path.insert(0, str(SANDBOX_DIR))
import container_policy


def test_sandbox_container_policy_enforces_hardening_and_blocks_metadata_egress() -> None:
    args = container_policy.build_hardened_docker_args(
        container_name="sbx-123",
        image="ghcr.io/oss-ai/sandbox:py312",
        workspace_host_dir="/tmp/workspaces/sbx-123",
        command=["pytest", "-q"],
    )
    assert "--cap-drop=ALL" in args
    assert "--security-opt=no-new-privileges:true" in args
    assert "--read-only" in args
    assert "--network=none" in args
    assert "--user=65532:65532" in args
    assert "--pids-limit=64" in args

    with pytest.raises(container_policy.SandboxPolicyViolationError):
        container_policy.build_hardened_docker_args(
            container_name="sbx-bad",
            image="bad/image:latest",
            workspace_host_dir="/var/run/docker.sock",
            command=["sh"],
        )

    with pytest.raises(container_policy.SandboxPolicyViolationError):
        container_policy.verify_docker_args_safe(["docker", "run", "--privileged", "alpine"])

    # Block cloud metadata IP, private RFC1918, loopback, and default-deny
    assert (
        container_policy.is_egress_destination_allowed(
            "http://169.254.169.254/latest/meta-data", allow_package_registries=True
        )
        is False
    )
    assert (
        container_policy.is_egress_destination_allowed(
            "http://127.0.0.1:8000", allow_package_registries=True
        )
        is False
    )
    assert (
        container_policy.is_egress_destination_allowed(
            "https://pypi.org/simple/", allow_package_registries=False
        )
        is False
    )
    assert (
        container_policy.is_egress_destination_allowed(
            "https://pypi.org/simple/", allow_package_registries=True
        )
        is True
    )
    # Reject non-HTTPS schemes, colon-injected volume mounts, and unspecified IPv4 0.0.0.0
    assert (
        container_policy.is_egress_destination_allowed(
            "http://pypi.org/simple/", allow_package_registries=True
        )
        is False
    )
    assert (
        container_policy.is_egress_destination_allowed(
            "https://0.0.0.0/", allow_package_registries=True
        )
        is False
    )
    with pytest.raises(container_policy.SandboxPolicyViolationError):
        container_policy.build_hardened_docker_args(
            container_name="sbx-colon",
            image="ghcr.io/oss-ai/sandbox:py312",
            workspace_host_dir="/tmp/ws:/etc:rw",
            command=["pytest"],
        )


def test_secret_scanner_and_patch_quality_flag_credentials_and_deleted_tests() -> None:
    fake_tok = "ghp_" + ("A" * 36)
    dirty_diff = f"--- a/src/config.py\n+++ b/src/config.py\n+TOKEN = '{fake_tok}'\n"
    secrets = scan_diff_for_secrets(dirty_diff)
    assert len(secrets) == 1
    assert secrets[0].pattern_name == "github_token"
    assert secrets[0].file_path == "src/config.py"

    scope_issues, warnings, _ = evaluate_patch_quality(
        diff_text=VALID_DIFF,
        allowed_paths=["src/index.ts"],
        protected_paths=[".env"],
    )
    assert scope_issues == []
    assert any("No test files modified" in w for w in warnings)


def test_full_stage_5_validation_and_workspace_cleanup(
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)

    def runner_dispatch(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/api/v1/sandbox/agent-runs":
            return httpx.Response(200, json={"run_id": "run-5", "status": "completed"})
        if request.method == "GET" and path == "/api/v1/sandbox/agent-runs/run-5/result":
            return httpx.Response(
                200,
                json={
                    "run_id": "run-5",
                    "diff_text": VALID_DIFF,
                    "used_tokens": 500,
                    "used_seconds": 6,
                    "used_cost_usd": 0.01,
                    "events": [],
                },
            )
        if request.method == "POST" and path == "/api/v1/sandbox/workspaces":
            return httpx.Response(201, json={"status": "ready"})
        if request.method == "POST" and path.endswith("/validate"):
            return httpx.Response(
                200,
                json={
                    "checks": [
                        {
                            "command": "npm test",
                            "category": "test",
                            "status": "passed",
                            "exit_code": 0,
                            "duration_ms": 1200,
                            "passed_count": 12,
                            "failed_count": 0,
                            "skipped_count": 0,
                            "tool_version": "vitest 2.0",
                            "output_excerpt": "12 passed",
                        }
                    ],
                    "resource_usage": {
                        "cpu_ms": 950,
                        "peak_memory_mb": 180,
                        "disk_mb": 12,
                        "wall_seconds": 3,
                    },
                    "logs_excerpt": "PASS src/index.test.ts",
                },
            )
        if request.method == "POST" and path.endswith("/destroy"):
            return httpx.Response(200, json={"cleanup_verified": True})
        return httpx.Response(404)

    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            sandbox=SandboxSettings(runner_url="https://sandbox.internal"),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(runner_dispatch)
        )

        exec_res = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
        assert exec_res.status_code == 200
        assert exec_res.json()["state"] == "validating"

        val_res = api_client.post(f"/api/v1/tasks/{task_id}/validate")
        assert val_res.status_code == 200
        body = val_res.json()
        assert body["state"] == "awaiting_review"
        report = body["validation_results"]
        assert report["overall_status"] == "passed"
        assert report["cleanup_verified"] is True
        assert report["checks"][0]["passed_count"] == 12

        ws_list = api_client.get("/api/v1/sandbox/workspaces", params={"task_id": task_id})
        assert ws_list.status_code == 200
        assert ws_list.json()["total_count"] == 1
        assert ws_list.json()["items"][0]["cleanup_status"] == "cleaned"
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_validation_failure_records_failed_workspace_status_and_deleted_test_block(
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
) -> None:
    deleted_test_diff = "--- a/tests/index.test.ts\n+++ /dev/null\n-test('a', () => {})\n"
    scope_issues, _, _ = evaluate_patch_quality(
        diff_text=deleted_test_diff,
        allowed_paths=["tests/index.test.ts"],
        protected_paths=[".env"],
    )
    assert any("Tests appear removed" in issue for issue in scope_issues)

    task_id = _create_planned_task(api_client, fake_github, fake_osv)

    def crashing_runner(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/api/v1/sandbox/agent-runs":
            return httpx.Response(200, json={"run_id": "run-crash", "status": "completed"})
        if request.method == "GET" and path == "/api/v1/sandbox/agent-runs/run-crash/result":
            return httpx.Response(
                200,
                json={
                    "run_id": "run-crash",
                    "diff_text": VALID_DIFF,
                    "used_tokens": 100,
                    "used_seconds": 1,
                    "used_cost_usd": 0.0,
                    "events": [],
                },
            )
        if request.method == "POST" and path == "/api/v1/sandbox/workspaces":
            return httpx.Response(201, json={"status": "ready"})
        if request.method == "POST" and path.endswith("/validate"):
            return httpx.Response(500, json={"detail": "runner crashed"})
        if request.method == "POST" and path.endswith("/destroy"):
            return httpx.Response(503, json={"detail": "cleanup unavailable"})
        return httpx.Response(404)

    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            sandbox=SandboxSettings(runner_url="https://sandbox.internal"),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(crashing_runner)
        )
        assert api_client.post(f"/api/v1/tasks/{task_id}/execute", json={}).status_code == 200

        failed_val = api_client.post(f"/api/v1/tasks/{task_id}/validate")
        assert failed_val.status_code == 503

        ws_list = api_client.get("/api/v1/sandbox/workspaces", params={"task_id": task_id})
        assert ws_list.status_code == 200
        ws = ws_list.json()["items"][0]
        assert ws["status"] == "failed"
        assert ws["cleanup_status"] == "cleanup_failed"
        assert ws["exit_code"] is None
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_vercel_sandbox_provision_timeout_reconciles_by_deterministic_name() -> None:
    import asyncio
    import uuid

    requests: list[str] = []

    def dispatch(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/vercel-sandbox/sandboxes":
            raise httpx.ReadTimeout("response timed out after remote create", request=request)
        if request.url.path == "/vercel-sandbox/sandboxes/oss-1234567890abcdef1234/stop":
            return httpx.Response(200, json={"cleanupVerified": True})
        return httpx.Response(404, json={"detail": "not found"})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as client:
            provider = VercelSandboxProvider(
                SandboxSettings(
                    runner_url="https://runner.example",
                    runner_token="runner-secret",
                ),
                http_client=client,
            )
            workspace_id = uuid.UUID("12345678-90ab-cdef-1234-567890abcdef")
            with pytest.raises(SandboxUnavailableError, match="timed out"):
                await provider.create_sandbox(
                    workspace_id=workspace_id,
                    task_id=uuid.uuid4(),
                    repository_full_name="example/demo",
                    pinned_commit_sha="a" * 40,
                    diff_text="",
                )

    asyncio.run(run())
    assert requests == [
        "/vercel-sandbox/sandboxes",
        "/vercel-sandbox/sandboxes/oss-1234567890abcdef1234/stop",
    ]



def test_sandbox_provider_credentials_503_is_reported_as_configuration_error() -> None:
    async def run() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                503,
                json={
                    "detail": (
                        "Vercel Sandbox credentials missing: configure VERCEL_OIDC_TOKEN "
                        "or VERCEL_TOKEN, VERCEL_PROJECT_ID and VERCEL_TEAM_ID."
                    )
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
            client = SandboxHttpClient(
                runner_url="https://sandbox.example.test",
                runner_token="test-runner-token",
                timeout_seconds=5,
                http_client=transport,
            )
            with pytest.raises(SandboxUnavailableError) as error:
                await client.request("POST", "/vercel-sandbox/sandboxes", json={})
            assert error.value.code == "SANDBOX_PROVIDER_CREDENTIALS_MISSING"
            assert "credentials are not configured" in str(error.value)

    asyncio.run(run())


def test_transient_sandbox_503_remains_an_upstream_error() -> None:
    async def run() -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                503, json={"detail": "Sandbox control plane is temporarily busy."}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
            client = SandboxHttpClient(
                runner_url="https://sandbox.example.test",
                runner_token="test-runner-token",
                timeout_seconds=5,
                http_client=transport,
            )
            with pytest.raises(SandboxUnavailableError) as error:
                await client.request("POST", "/vercel-sandbox/sandboxes", json={})
            assert error.value.code == "SANDBOX_UPSTREAM_ERROR"

    asyncio.run(run())
