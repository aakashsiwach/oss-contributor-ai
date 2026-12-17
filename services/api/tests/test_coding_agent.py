"""Tests for Stage 4.4-4.5 CodingAgent adapters, fail-closed sandbox, scope & budget controls."""

import asyncio
import base64
import hashlib
import uuid
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.coding_agent import (
    CodingAgentTaskInput,
    ScopeViolationError,
    VercelSandboxCodingAgent,
    parse_and_validate_patch,
    validate_patch_artifacts,
    verify_patch_digest,
)
from app.config import SandboxSettings
from app.sandbox_provider import SandboxCreateResult
from tests.conftest import FakeGitHub, FakeOSV
from tests.test_tasks_api import _seed_context

VALID_DIFF = """--- a/src/index.ts
+++ b/src/index.ts
@@ -1,2 +1,3 @@
 export function parse(q: string) {
+  if (!q) return "";
   return q.trim();
 }
"""


def _create_planned_task(api_client: TestClient, fake_github: FakeGitHub, fake_osv: FakeOSV) -> str:
    ctx_id = _seed_context(api_client, fake_github, fake_osv)
    created = api_client.post(
        "/api/v1/tasks",
        json={
            "context_id": ctx_id,
            "github_url": "https://github.com/example/demo/issues/42",
            "title": "Fix empty string handling",
            "allowed_paths": ["src/index.ts"],
            "budget": {"max_tokens": 5000, "max_wall_seconds": 300, "max_retries": 1},
        },
    )
    task_id = str(created.json()["id"])
    planned = api_client.post(f"/api/v1/tasks/{task_id}/plan", json={})
    assert planned.status_code == 200
    assert planned.json()["state"] == "awaiting_execution"
    return task_id


def test_patch_validation_enforces_scope_protected_paths_and_sha256() -> None:
    meta = parse_and_validate_patch(VALID_DIFF, allowed_paths=["src/index.ts"])
    assert meta.changed_files == ["src/index.ts"]
    assert meta.added_lines == 1
    assert meta.deleted_lines == 0
    assert verify_patch_digest(VALID_DIFF, meta.patch_sha256) is True

    with pytest.raises(ScopeViolationError, match="out-of-scope"):
        parse_and_validate_patch(VALID_DIFF, allowed_paths=["other/file.ts"])

    bad_workflow_diff = (
        "--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n+run: evil\n"
    )
    with pytest.raises(ScopeViolationError, match="protected path"):
        parse_and_validate_patch(bad_workflow_diff, allowed_paths=[])

    with pytest.raises(ScopeViolationError, match="Binary"):
        parse_and_validate_patch("Binary files a/foo and b/foo differ\n", allowed_paths=[])


def test_image_artifacts_are_scoped_signature_checked_and_hash_bound() -> None:
    content = b"\x89PNG\r\n\x1a\n" + b"image-payload"
    encoded = base64.b64encode(content).decode("ascii")
    digest = hashlib.sha256(content).hexdigest()
    raw = {
        "path": "assets/bird/duck.png",
        "media_type": "image/png",
        "content_base64": encoded,
        "sha256": digest,
    }

    artifacts = validate_patch_artifacts(
        [raw],
        allowed_paths=["assets/bird"],
        protected_paths=[],
    )
    patch = parse_and_validate_patch(
        "",
        allowed_paths=["assets/bird"],
        protected_paths=[],
        artifacts=artifacts,
    )
    assert patch.diff_text == ""
    assert patch.changed_files == ["assets/bird/duck.png"]
    assert patch.artifacts[0].sha256 == digest
    assert verify_patch_digest("", patch.patch_sha256, artifacts)

    altered = dict(raw, sha256="0" * 64)
    with pytest.raises(ScopeViolationError, match="SHA-256"):
        validate_patch_artifacts([altered], allowed_paths=["assets/bird"], protected_paths=[])

    wrong_signature = dict(
        raw,
        path="assets/bird/duck.gif",
        media_type="image/gif",
    )
    with pytest.raises(ScopeViolationError, match="signature"):
        validate_patch_artifacts(
            [wrong_signature], allowed_paths=["assets/bird"], protected_paths=[]
        )

    with pytest.raises(ScopeViolationError, match="out-of-scope"):
        validate_patch_artifacts([raw], allowed_paths=["src"], protected_paths=[])

    with pytest.raises(ScopeViolationError, match="protected path"):
        validate_patch_artifacts([raw], allowed_paths=["assets"], protected_paths=["assets/**"])


def test_execute_fails_closed_without_sandbox_runner(
    api_client: TestClient, fake_github: FakeGitHub, fake_osv: FakeOSV
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)
    res = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
    assert res.status_code == 503
    assert "SANDBOX_RUNNER_URL" in res.json()["detail"]


def test_execute_with_mocked_sandbox_runner_and_retry_limits(
    api_client: TestClient, fake_github: FakeGitHub, fake_osv: FakeOSV
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)

    runner_requests: list[dict[str, object]] = []

    def runner_dispatch(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/v1/sandbox/agent-runs":
            runner_requests.append(
                {
                    "auth": request.headers.get("Authorization"),
                    "body": request.content.decode("utf-8"),
                }
            )
            return httpx.Response(200, json={"run_id": "run-abc", "status": "completed"})
        if (
            request.method == "GET"
            and request.url.path == "/api/v1/sandbox/agent-runs/run-abc/result"
        ):
            return httpx.Response(
                200,
                json={
                    "run_id": "run-abc",
                    "diff_text": VALID_DIFF,
                    "used_tokens": 1200,
                    "used_seconds": 14,
                    "used_cost_usd": 0.05,
                    "events": [
                        {
                            "kind": "command",
                            "message": "Ran npm test cleanly",
                            "timestamp": "2026-12-02T00:00:00Z",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            github_token="ghp_secret_never_leak",
            sandbox=SandboxSettings(
                runner_url="https://sandbox.internal",
                runner_token="runner-secret",
                default_agent="mini-swe-agent",
            ),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(runner_dispatch)
        )

        res = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
        assert res.status_code == 200
        body = res.json()
        assert body["state"] == "validating"
        assert body["agent_provider"] == "mini-swe-agent"
        assert body["run_id"] == "run-abc"
        assert body["budget"]["used_tokens"] == 1200
        # retry_count tracks retries after the initial run; attempts_started is internal.
        assert body["retry_count"] == 0
        assert body["patch_metadata"]["changed_files"] == ["src/index.ts"]
        assert verify_patch_digest(VALID_DIFF, body["patch_metadata"]["patch_sha256"])

        # Never leak GitHub credentials to coding agent / sandbox runner.
        assert runner_requests
        assert "ghp_secret_never_leak" not in str(runner_requests[0]["body"])
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_execute_rejects_out_of_scope_diff_and_respects_retry_cap(
    api_client: TestClient, fake_github: FakeGitHub, fake_osv: FakeOSV
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)

    def bad_scope_dispatch(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, json={"run_id": "run-bad", "status": "completed"})
        return httpx.Response(
            200,
            json={
                "run_id": "run-bad",
                "diff_text": "--- a/secret.py\n+++ b/secret.py\n+x = 1\n",
                "used_tokens": 100,
                "used_seconds": 2,
                "used_cost_usd": 0.0,
                "events": [],
            },
        )

    current = api_client.app.state.settings  # type: ignore[attr-defined]
    prev_client = getattr(api_client.app.state, "sandbox_http_client", None)
    try:
        api_client.app.state.settings = replace(  # type: ignore[attr-defined]
            current,
            sandbox=SandboxSettings(runner_url="https://sandbox.internal"),
        )
        api_client.app.state.sandbox_http_client = httpx.AsyncClient(  # type: ignore[attr-defined]
            transport=httpx.MockTransport(bad_scope_dispatch)
        )
        blocked = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
        assert blocked.status_code == 422

        retried = api_client.post(f"/api/v1/tasks/{task_id}/retry")
        assert retried.status_code == 200
        # The explicit state transition is not itself a coding retry or execution.
        assert retried.json()["retry_count"] == 0
        assert retried.json()["state"] == "awaiting_execution"

        # Retried task can both regenerate a plan and re-execute (failing again moves it back to failed).
        replanned = api_client.post(f"/api/v1/tasks/{task_id}/plan", json={})
        assert replanned.status_code == 200
        assert replanned.json()["state"] == "awaiting_execution"

        reblocked = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
        assert reblocked.status_code == 422
        assert api_client.get(f"/api/v1/tasks/{task_id}").json()["state"] == "failed"

        over_cap = api_client.post(f"/api/v1/tasks/{task_id}/retry")
        assert over_cap.status_code == 409
    finally:
        api_client.app.state.settings = current  # type: ignore[attr-defined]
        api_client.app.state.sandbox_http_client = prev_client  # type: ignore[attr-defined]


def test_patch_validation_blocks_deletions_of_protected_or_out_of_scope_files() -> None:
    delete_ci_diff = (
        f"--- a/.github/workflows/ci.yml\n+++ /dev/null\n@@ -1 +0,0 @@\n-name: CI\n{VALID_DIFF}"
    )
    with pytest.raises(ScopeViolationError, match="protected path"):
        parse_and_validate_patch(delete_ci_diff, allowed_paths=["src/index.ts"])

    delete_uppercase_env = "--- a/.ENV\n+++ /dev/null\n-SECRET=1\n"
    with pytest.raises(ScopeViolationError, match="protected path"):
        parse_and_validate_patch(delete_uppercase_env, allowed_paths=[])

    delete_outside_diff = f"--- a/other/secret.py\n+++ /dev/null\n-x = 1\n{VALID_DIFF}"
    with pytest.raises(ScopeViolationError, match="out-of-scope"):
        parse_and_validate_patch(delete_outside_diff, allowed_paths=["src/index.ts"])

    # Hunk lines deleting '-- comment' produce '--- comment' lines and must not break path checks.
    sql_comment_diff = (
        "--- a/src/index.ts\n"
        "+++ b/src/index.ts\n"
        "@@ -1,2 +1,2 @@\n"
        "--- legacy sql comment\n"
        "+// clean comment\n"
    )
    meta = parse_and_validate_patch(sql_comment_diff, allowed_paths=["src/index.ts"])
    assert meta.changed_files == ["src/index.ts"]
    assert meta.deleted_lines == 1
    assert meta.added_lines == 1


def test_retry_from_failed_planning_returns_to_created_and_allows_replan(
    api_client: TestClient, fake_github: FakeGitHub, fake_osv: FakeOSV
) -> None:
    ctx_id = _seed_context(api_client, fake_github, fake_osv)
    created = api_client.post(
        "/api/v1/tasks",
        json={"context_id": ctx_id, "title": "Retry failed planning task"},
    )
    task_id = created.json()["id"]

    # Requesting an unconfigured external provider transitions the task to failed with no plan.
    bad_plan = api_client.post(
        f"/api/v1/tasks/{task_id}/plan",
        json={"provider": "openrouter"},
    )
    assert bad_plan.status_code == 422
    assert api_client.get(f"/api/v1/tasks/{task_id}").json()["state"] == "failed"

    retried = api_client.post(f"/api/v1/tasks/{task_id}/retry")
    assert retried.status_code == 200
    assert retried.json()["state"] == "created"
    # Failed planning never entered the coding agent.
    assert retried.json()["retry_count"] == 0

    replanned = api_client.post(f"/api/v1/tasks/{task_id}/plan", json={})
    assert replanned.status_code == 200
    assert replanned.json()["state"] == "awaiting_execution"


def test_vercel_coding_agent_preserves_execution_error_when_cleanup_also_fails() -> None:
    class Model:
        def __init__(self):
            self.last_usage = {"total_tokens": 100, "cost_usd": 0.01}

        async def generate_plan_json(self, **kwargs):
            return {"diff_text": VALID_DIFF, "summary": "test patch"}

    class Provider:
        async def create_sandbox(self, **kwargs):
            return SandboxCreateResult(
                provider="vercel",
                sandbox_ref="sandbox-1",
                status="running",
            )

        async def execute_validation(self, **kwargs):
            raise RuntimeError("sandbox command polling failed")

        async def destroy_sandbox(self, *args):
            raise RuntimeError("sandbox cleanup failed")

    agent = VercelSandboxCodingAgent.__new__(VercelSandboxCodingAgent)
    agent.name = "mini-swe-agent"
    agent._model_provider = Model()
    agent._provider = Provider()
    task = CodingAgentTaskInput(
        task_id=str(uuid.uuid4()),
        repository_full_name="example/demo",
        pinned_commit_sha="a" * 40,
        title="Fix empty string handling",
        problem_statement="Handle empty query values.",
        allowed_paths=["src/index.ts"],
        protected_paths=[],
        validation_commands=["npm test"],
        max_tokens=1000,
        max_wall_seconds=300,
    )

    async def run():
        with pytest.raises(RuntimeError, match="sandbox command polling failed"):
            await agent.start_task(task)

    asyncio.run(run())


def test_vercel_coding_agent_resumes_persisted_diff_without_model_call() -> None:
    class Provider:
        async def create_sandbox(self, **kwargs):
            assert kwargs["diff_text"] == VALID_DIFF
            return SandboxCreateResult(
                provider="vercel",
                sandbox_ref="sandbox-resumed",
                status="running",
            )

        async def execute_validation(self, **kwargs):
            return {
                "checks": [{"exit_code": 0}],
                "resource_usage": {"wall_seconds": 1},
            }

        async def destroy_sandbox(self, *args):
            return {"cleanup_verified": True}

    checkpoints = []
    agent = VercelSandboxCodingAgent.__new__(VercelSandboxCodingAgent)
    agent.name = "mini-swe-agent"
    agent._results = {}
    # A persisted diff must bypass inference entirely.
    agent._model_provider = None
    agent._provider = Provider()
    task = CodingAgentTaskInput(
        task_id=str(uuid.uuid4()),
        repository_full_name="example/demo",
        pinned_commit_sha="a" * 40,
        title="Resume verified patch",
        problem_statement="Resume the already generated patch.",
        allowed_paths=["src/index.ts"],
        protected_paths=[],
        validation_commands=["npm test"],
        max_tokens=1000,
        max_wall_seconds=300,
        run_id="vercel-resume-test",
        workspace_id=str(uuid.uuid4()),
        sandbox_ref="sandbox-resumed",
        resume_diff_text=VALID_DIFF,
        resume_usage={"total_tokens": 100, "cost_usd": 0.01},
        checkpoint=lambda status, details: checkpoints.append((status, details)),
    )

    async def run():
        status = await agent.start_task(task)
        assert status.status == "completed"
        result = await agent.collect_result(status.run_id)
        assert result.diff_text == VALID_DIFF

    asyncio.run(run())

    statuses = [status for status, _ in checkpoints]
    assert "model_completed" not in statuses
    assert "sandbox_provisioning" in statuses
    assert "patch_verified" in statuses


def test_vercel_coding_agent_fails_when_successful_execution_cleanup_is_unverified() -> None:
    from app.sandbox_http import SandboxUnavailableError

    class Model:
        def __init__(self):
            self.last_usage = {"total_tokens": 100, "cost_usd": 0.01}
            self.last_route = None

        async def generate_plan_json(self, **kwargs):
            return {"diff_text": VALID_DIFF, "summary": "test patch"}

    class Provider:
        async def create_sandbox(self, **kwargs):
            return SandboxCreateResult(
                provider="vercel",
                sandbox_ref="sandbox-1",
                status="running",
            )

        async def execute_validation(self, **kwargs):
            return {"checks": [{"exit_code": 0}], "resource_usage": {}}

        async def destroy_sandbox(self, *args):
            return {"cleanup_verified": False}

    agent = VercelSandboxCodingAgent.__new__(VercelSandboxCodingAgent)
    agent.name = "mini-swe-agent"
    agent._model_provider = Model()
    agent._provider = Provider()
    task = CodingAgentTaskInput(
        task_id=str(uuid.uuid4()),
        repository_full_name="example/demo",
        pinned_commit_sha="a" * 40,
        title="Fix empty string handling",
        problem_statement="Handle empty query values.",
        allowed_paths=["src/index.ts"],
        protected_paths=[],
        validation_commands=["npm test"],
        max_tokens=1000,
        max_wall_seconds=300,
    )

    async def run():
        with pytest.raises(SandboxUnavailableError, match="cleanup could not be verified"):
            await agent.start_task(task)

    asyncio.run(run())
