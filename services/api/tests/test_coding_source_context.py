"""The coding agent sees the real files, and its patch is anchored to them and tested."""

import asyncio
import base64
import subprocess
import uuid
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app import workflow_orchestrator
from app.config import ModelSettings, SandboxSettings
from app.github_client import GitHubClient, GitHubRateLimitError
from app.github_pr_service import _split_diff_by_file, apply_unified_diff_in_memory
from app.model_router import ModelRouteExhausted, describe_model_failure
from app.models import BackgroundJob, ContributionTask
from app.patch_rebase import PatchMismatchError, SourceContext, rebase_patch
from app.provider_adapters import (
    OpenAICompatibleModelProvider,
    ProviderConnectionError,
    ProviderHTTPError,
    ProviderInvalidResponseError,
)
from app.routes.tasks import _model_time_limits
from app.source_context import (
    MAX_OMITTED_LISTED,
    MAX_SOURCE_FETCHES,
    MAX_SOURCE_FILES,
    collect_source_context,
)
from app.task_planner import OllamaModelProvider, OpenRouterModelProvider
from app.validation_engine import scan_diff_for_secrets
from tests.conftest import FakeGitHub, FakeOSV
from tests.test_coding_agent import _create_planned_task

SOURCE = "export function parse(q: string) {\n  return q.trim();\n}\n"
NUMBERED = "".join(f"line {n}\n" for n in range(1, 21))


@pytest.mark.parametrize(
    ("source", "diff", "expected"),
    [
        pytest.param(
            NUMBERED,
            "--- a/f.txt\n+++ b/f.txt\n@@ -2,9 +2,1 @@\n line 11\n-line 12\n+changed\n line 13\n",
            NUMBERED.replace("line 12\n", "changed\n"),
            id="wrong-start-and-counts",
        ),
        pytest.param(
            "same\nx\nsame\nx\nsame\nx\n",
            "--- a/f.txt\n+++ b/f.txt\n@@ -3,2 +3,2 @@\n same\n-x\n+y\n",
            "same\nx\nsame\ny\nsame\nx\n",
            id="repeated-context-uses-stated-line",
        ),
        pytest.param(
            "a\n\nb\n",
            "--- a/f.txt\n+++ b/f.txt\n@@ -1,3 +1,4 @@\n a\n\n+new\n b\n\n",
            "a\n\nnew\nb\n",
            id="unprefixed-blank-context",
        ),
        pytest.param(
            "a\nb",
            "--- a/f.txt\n+++ b/f.txt\n@@ -1,2 +1,3 @@\n a\n b\n+c\n",
            "a\nb\nc",
            id="no-final-newline",
        ),
        pytest.param(
            NUMBERED,
            "--- a/f.txt\n+++ b/f.txt\n@@ -5,0 +6 @@\n+inserted\n",
            NUMBERED.replace("line 5\n", "line 5\ninserted\n"),
            id="insertion-without-context",
        ),
        pytest.param(
            "a\n\x0c\nb\u2028b\nc\nd\ne\nf\ng\nh\n",
            "--- a/f.txt\n+++ b/f.txt\n@@ -7,3 +7,3 @@\n f\n-g\n+G\n h\n",
            "a\n\x0c\nb\u2028b\nc\nd\ne\nf\nG\nh\n",
            id="form-feed-and-line-separator",
        ),
        pytest.param(
            None,
            "--- /dev/null\n+++ b/f.txt\n@@ -0,0 +1,9 @@\n+one\n+two\n",
            "one\ntwo\n",
            id="new-file",
        ),
        pytest.param(
            "a\nb\n",
            "--- a/f.txt\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n",
            None,
            id="deleted-file",
        ),
    ],
)
def test_rebased_patch_applies_with_git_and_in_memory(
    tmp_path: Path, source: str | None, diff: str, expected: str | None
) -> None:
    target = tmp_path / "f.txt"
    files = {} if source is None else {"f.txt": source}
    if source is not None:
        target.write_bytes(source.encode())
    rebased = rebase_patch(diff, SourceContext(files=files, existing=frozenset(files)))

    subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, check=True)
    (tmp_path / "p.diff").write_bytes(rebased.encode())
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "apply", "p.diff"], cwd=tmp_path, check=True
    )

    assert (target.read_bytes().decode() if target.exists() else None) == expected
    if expected is not None:
        # Pull request creation applies the same patch without git.
        [(_, _, lines)] = _split_diff_by_file(rebased)
        applied = apply_unified_diff_in_memory(source, lines)
        assert applied is not None
        assert applied.rstrip("\n") == expected.rstrip("\n")


@pytest.mark.parametrize(
    ("diff", "message"),
    [
        ("--- a/a.ts\n+++ b/a.ts\n@@ -1 +1 @@\n-invented\n+x\n", "does not match 'a.ts'"),
        ("--- a/big.ts\n+++ b/big.ts\n@@ -1 +1 @@\n-a\n+x\n", "not shown .too large"),
        ("--- a/other.ts\n+++ b/other.ts\n@@ -1 +1 @@\n-a\n+x\n", "not shown .not among"),
        ("--- a/none.ts\n+++ b/none.ts\n@@ -1 +1 @@\n-a\n+x\n", "does not exist"),
        ("--- /dev/null\n+++ b/a.ts\n@@ -0,0 +1 @@\n+x\n", "already exists"),
        ("--- a/a.ts\n+++ b/b.ts\n@@ -1 +1 @@\n-a\n+x\n", "renames"),
        ("--- a/a.ts\n+++ b/a.ts\n@@ -1 +1 @@\n-a\n+a\n", "no change"),
        ("--- a/a.ts\n+++ b/a.ts\n@@ ... @@\n+x\n", "without context"),
        ("--- a/a.ts\n+++ b/a.ts\n+x\n", "without context"),
        ("--- a/a.ts\n+++ b/a.ts\n@@ -1,2 +1,3 @@\n+x\n", "without context"),
        ("--- a/a.ts\n+++ b/a.ts\n@@ -9,0 +10 @@\n+x\n", "without context"),
        ("I could not do it.", "did not return a unified diff"),
    ],
)
def test_rebase_rejects_patches_that_do_not_fit_the_source(diff: str, message: str) -> None:
    context = SourceContext(
        files={"a.ts": "a\nb\n"},
        omitted={"big.ts": "too large for the context budget"},
        existing=frozenset({"a.ts", "big.ts", "other.ts"}),
    )
    with pytest.raises(PatchMismatchError, match=message):
        rebase_patch(diff, context)


class _Files:
    def __init__(self, files: dict[str, str], *, truncated: bool = False) -> None:
        self.files = files
        self.truncated = truncated
        self.fetched: list[str] = []

    async def get_tree(self, owner: str, repo: str, sha: str) -> dict:
        listed = [] if self.truncated else self.files
        return {
            "truncated": self.truncated,
            "tree": [
                {
                    "type": "blob",
                    "path": path,
                    "size": len(self.files[path]),
                    "mode": "120000" if path.endswith(".link") else "100644",
                }
                for path in listed
            ],
        }

    async def list_directory_files(self, owner, repo, path, *, ref):  # type: ignore[no-untyped-def]
        inside = [name for name in self.files if name.startswith(f"{path}/")]
        return [
            {"type": "file", "path": name, "size": len(self.files[name])} for name in inside
        ] or None

    async def get_file_content(self, owner, repo, path, *, ref, max_bytes):  # type: ignore[no-untyped-def]
        assert ref == "c" * 40
        self.fetched.append(path)
        text = self.files.get(path)
        return None if text is None else (text, len(text))


def _collect(client: _Files, allowed: list[str], max_chars: int = 1000) -> SourceContext:
    return asyncio.run(
        collect_source_context(
            client,  # type: ignore[arg-type]
            repository_full_name="example/demo",
            commit_sha="c" * 40,
            allowed_paths=allowed,
            protected_paths=[],
            max_chars=max_chars,
        )
    )


def test_source_context_is_scoped_bounded_and_free_of_secrets() -> None:
    client = _Files(
        {
            "src/a.ts": "a\n",
            "src/key.ts": f"const k = 'ghp_{'a' * 30}';\n",
            "src/large.ts": "x" * 5000,
            "src/windows.ts": "a\r\n",
            "src/binary.dat": "\x00",
            "src/alias.link": "a.ts",
            "src/.env": "TOKEN=1\n",
            "unrelated.ts": "private\n",
        }
    )
    context = _collect(client, ["src", "docs/new.md"])

    assert context.files == {"src/a.ts": "a\n"}
    assert context.omitted == {
        "src/.env": "protected path",
        "src/alias.link": "symbolic link",
        "src/binary.dat": "not UTF-8 text",
        "src/key.ts": "contains credential-like content",
        "src/large.ts": "too large for the context budget",
        "src/windows.ts": "uses CRLF line endings",
    }
    assert "unrelated.ts" in context.existing
    assert not {"src/.env", "src/large.ts", "unrelated.ts"} & set(client.fetched)


def test_source_context_reads_named_files_when_the_tree_is_truncated() -> None:
    client = _Files({"src/a.ts": "a\n"}, truncated=True)
    context = _collect(client, ["src/a.ts", "src/new.ts"])
    assert context.files == {"src/a.ts": "a\n"}
    assert context.omitted == {}
    assert context.missing == ["src/new.ts"]


def test_source_context_lists_a_directory_missing_from_a_truncated_tree() -> None:
    context = _collect(_Files({"packages/zeta/a.ts": "a\n"}, truncated=True), ["packages/zeta"])
    assert context.files == {"packages/zeta/a.ts": "a\n"}


@pytest.mark.parametrize(
    ("suffix", "text", "files", "fetches"),
    [
        ("ts", "a\n", MAX_SOURCE_FILES, MAX_SOURCE_FILES),
        ("ts", "a\r\n", 0, MAX_SOURCE_FETCHES),
        ("PNG", "\x00", 0, 0),
    ],
)
def test_large_directories_stay_within_request_and_prompt_limits(
    suffix: str, text: str, files: int, fetches: int
) -> None:
    client = _Files({f"src/{n}.{suffix}": text for n in range(500)})
    context = _collect(client, ["src"])
    assert len(context.files) == files
    assert len(client.fetched) == fetches
    assert len(context.omitted) <= MAX_OMITTED_LISTED


def test_directory_path_is_not_read_as_a_file(fake_github: FakeGitHub) -> None:
    listing = [{"type": "file", "path": "src/a.ts"}, {"type": "dir", "path": "src/b"}]
    fake_github.handler = lambda request: httpx.Response(200, json=listing)
    client = GitHubClient()
    assert asyncio.run(client.get_file_content("a", "b", "src", ref="c")) is None
    assert asyncio.run(client.list_directory_files("a", "b", "src", ref="c")) == listing[:1]


@pytest.mark.parametrize(
    ("missing", "expected"),
    [(["src/new.ts"], True), (["NEW.md"], True), (["invented/a.ts"], False), ([], False)],
)
def test_missing_paths_must_fit_the_repository_layout(missing: list[str], expected: bool) -> None:
    context = SourceContext(existing=frozenset({"src/a.ts", "README.md"}), missing=missing)
    assert context.can_create_missing() is expected
    assert replace(context, listing_complete=False).can_create_missing() is True


class _Model:
    name = "fake"
    last_route = None

    def __init__(self, diff: str | None = None, error: Exception | None = None) -> None:
        self.diff = diff
        self.error = error
        self.payloads: list[dict] = []
        # More than the 8192 output cap: prompt tokens count toward the task budget only.
        self.last_usage = {"total_tokens": 9000, "cost_usd": 0.01}

    async def generate_plan_json(self, *, system_prompt: str, user_payload: dict) -> dict:
        self.payloads.append(user_payload)
        if self.error is not None:
            raise self.error
        return {"diff_text": self.diff, "summary": "Guard empty input."}


class _Sandbox:
    """Vercel control plane that records commands and uploaded patches."""

    def __init__(self, failing: str | None = None, files: dict[str, str] | None = None) -> None:
        self.failing = failing
        self.files = files or {}
        self.commands: list[str] = []
        self.networks: list[str] = []
        self.patches: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        import json

        path = request.url.path
        if path.endswith("/sandboxes"):
            self.patches.append(json.loads(request.content)["files"][0]["content"])
            return httpx.Response(201, json={"sandboxName": "sbx", "status": "running"})
        if path.endswith("/stop"):
            return httpx.Response(200, json={"status": "stopped", "cleanupVerified": True})
        if path.endswith("/files"):
            found = {name: {"content": text} for name, text in self.files.items()}
            return httpx.Response(200, json={"files": {"setup.py": {"content": None}, **found}})
        if path.endswith("/commands"):
            body = json.loads(request.content)
            self.networks.append(body["networkMode"])
            self.commands.append(" ".join([body["cmd"], *body["args"]]))
            return httpx.Response(202, json={"cmdId": "cmd", "status": "running"})
        failed = self.commands[-1] == self.failing
        return httpx.Response(
            200,
            json={
                "cmdId": "cmd",
                "status": "completed",
                "exitCode": 1 if failed else 0,
                "durationMs": 1,
                "stdout": "",
                "stderr": f"cause ghp_{'a' * 30}" if failed else "",
                "telemetry": {"activeCpuUsageMs": 700},
            },
        )


@pytest.fixture
def vercel_run(
    api_client: TestClient,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
    monkeypatch: pytest.MonkeyPatch,
):  # type: ignore[no-untyped-def]
    """Plan a task, then return a function that wires a model and sandbox into the app."""
    state = api_client.app.state  # type: ignore[attr-defined]
    task_id = _create_planned_task(api_client, fake_github, fake_osv)
    seeded = fake_github.handler

    def github(request: httpx.Request) -> httpx.Response:
        if "/git/trees/" in request.url.path:
            entry = {"type": "blob", "path": "src/index.ts", "size": len(SOURCE)}
            return httpx.Response(200, json={"truncated": False, "tree": [entry]})
        if request.url.path.endswith("/contents/src/index.ts"):
            content = base64.b64encode(SOURCE.encode()).decode()
            return httpx.Response(
                200,
                json={
                    "type": "file",
                    "encoding": "base64",
                    "content": content,
                    "size": len(SOURCE),
                },
            )
        return seeded(request)

    fake_github.handler = github

    def wire(model: _Model, sandbox: _Sandbox) -> str:
        monkeypatch.setattr("app.coding_agent.select_model_provider", lambda settings: model)
        state.settings = replace(
            state.settings,
            model=ModelSettings(openrouter_api_key="test-key", model_name="test/model"),
            sandbox=SandboxSettings(
                runner_url="https://runner.test/vercel-sandbox",
                runner_token="t",
                provider="vercel",
                poll_interval_seconds=0.01,
            ),
        )
        state.sandbox_http_client = httpx.AsyncClient(transport=httpx.MockTransport(sandbox))
        return task_id

    return wire


# Correct edit, wrong position and counts: what models typically return.
MISNUMBERED_DIFF = (
    "--- a/src/index.ts\n+++ b/src/index.ts\n@@ -40,7 +40,9 @@\n"
    ' export function parse(q: string) {\n+  if (!q) return "";\n   return q.trim();\n'
)


def _set_token_budget(session: Session, task_id: str, max_tokens: int) -> None:
    task = session.get(ContributionTask, uuid.UUID(task_id))
    assert task is not None
    task.budget = {**task.budget, "max_tokens": max_tokens}
    session.commit()


def test_agent_sees_source_and_validation_tests_the_patched_code(
    api_client: TestClient, db_session: Session, vercel_run
) -> None:  # type: ignore[no-untyped-def]
    model, sandbox = _Model(MISNUMBERED_DIFF), _Sandbox()
    task_id = vercel_run(model, sandbox)
    _set_token_budget(db_session, task_id, 60_000)

    executed = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})

    assert executed.status_code == 200, executed.json()
    assert model.payloads[0]["source_files"] == {"src/index.ts": SOURCE}
    assert model.payloads[0]["acceptance_criteria"]
    assert "@@ -1,3 +1,4 @@" in executed.json()["patch_metadata"]["diff_text"]

    sandbox.commands.clear()
    validated = api_client.post(f"/api/v1/tasks/{task_id}/validate")
    assert validated.status_code == 200, validated.json()
    assert sandbox.commands[0] == "git apply .oss-contributor-patch.diff"
    assert len(sandbox.commands) > 1
    assert all(patch.endswith("\n") for patch in sandbox.patches)


def test_validation_stops_when_the_patch_does_not_apply(
    api_client: TestClient, db_session: Session, vercel_run
) -> None:  # type: ignore[no-untyped-def]
    sandbox = _Sandbox(failing="git apply .oss-contributor-patch.diff")
    task_id = vercel_run(_Model(MISNUMBERED_DIFF), sandbox)
    _set_token_budget(db_session, task_id, 60_000)
    assert api_client.post(f"/api/v1/tasks/{task_id}/execute", json={}).status_code == 200

    sandbox.commands.clear()
    report = api_client.post(f"/api/v1/tasks/{task_id}/validate").json()["validation_results"]
    assert report["overall_status"] == "failed"
    assert sandbox.commands == ["git apply .oss-contributor-patch.diff"]


@pytest.mark.parametrize(
    ("error", "status", "reason"),
    [
        (
            ModelRouteExhausted(
                "x",
                [
                    ("openrouter", "a/b", ProviderConnectionError("openrouter", timed_out=True)),
                    ("openrouter", "openrouter/free", ProviderHTTPError("openrouter", 429)),
                ],
            ),
            502,
            "openrouter (a/b): timed out; openrouter (openrouter/free): HTTP 429, throttled",
        ),
        (ProviderHTTPError("openrouter", 401), 422, "HTTP 401, key rejected"),
    ],
)
def test_model_failure_reason_is_recorded(
    api_client: TestClient, vercel_run, error: Exception, status: int, reason: str
) -> None:  # type: ignore[no-untyped-def]
    task_id = vercel_run(_Model(error=error), _Sandbox())
    response = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})
    assert response.status_code == status
    assert reason in response.json()["detail"]
    task = api_client.get(f"/api/v1/tasks/{task_id}").json()
    assert task["state"] == "failed"
    assert reason in task["error_detail"]


def test_failure_descriptions_never_quote_model_output() -> None:
    class Leaky(ValueError):
        pass

    assert describe_model_failure(Leaky("secret model output")) == "Leaky"


def test_github_failure_before_the_run_keeps_the_task_ready(
    api_client: TestClient, vercel_run, monkeypatch: pytest.MonkeyPatch
) -> None:  # type: ignore[no-untyped-def]
    model = _Model(MISNUMBERED_DIFF)
    task_id = vercel_run(model, _Sandbox())

    async def limited(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise GitHubRateLimitError("GitHub API rate limit exceeded.", retry_after=30)

    monkeypatch.setattr("app.routes.tasks.collect_source_context", limited)
    assert api_client.post(f"/api/v1/tasks/{task_id}/execute", json={}).status_code == 502
    assert api_client.get(f"/api/v1/tasks/{task_id}").json()["state"] == "awaiting_execution"
    assert model.payloads == []


def test_truncated_model_output_is_reported_as_such() -> None:
    body = {"choices": [{"finish_reason": "length", "message": {"content": '{"diff_text": "--'}}]}
    provider = OpenAICompatibleModelProvider(
        provider="openrouter",
        api_key="k",
        model_name="m",
        timeout_seconds=5,
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body)),
    )
    with pytest.raises(ProviderInvalidResponseError, match="output-token limit"):
        asyncio.run(provider.generate_plan_json(system_prompt="s", user_payload={}))


@pytest.mark.parametrize("action", ["", "/retry", "/retry-stage", "/resume"])
def test_free_mode_rejects_workflow_actions_without_queueing(
    api_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHub,
    fake_osv: FakeOSV,
    action: str,
) -> None:
    task_id = _create_planned_task(api_client, fake_github, fake_osv)
    task = db_session.get(ContributionTask, uuid.UUID(task_id))
    assert task is not None
    task.state = "created"
    workflow, _ = workflow_orchestrator.start_workflow(
        db_session, task=task, owner_id=None, autonomy_policy="review_before_submit"
    )
    workflow.status = "failed"
    db_session.commit()
    jobs = db_session.query(BackgroundJob).count()
    state = api_client.app.state  # type: ignore[attr-defined]
    state.settings = replace(state.settings, execution_mode="FREE_MODE")

    response = api_client.post(f"/api/v1/tasks/{task_id}/workflow{action}")

    assert response.status_code == 409
    assert "EXECUTION_MODE=AI_MODE" in response.json()["detail"]
    assert db_session.query(BackgroundJob).count() == jobs
    db_session.refresh(workflow)
    assert workflow.status == "failed"


@pytest.mark.parametrize("planned", [[], ["invented/file.ts"]])
def test_run_without_usable_files_stops_before_the_paid_model_call(
    api_client: TestClient, db_session: Session, vercel_run, planned: list[str]
) -> None:  # type: ignore[no-untyped-def]
    model = _Model(MISNUMBERED_DIFF)
    task_id = vercel_run(model, _Sandbox())
    task = db_session.get(ContributionTask, uuid.UUID(task_id))
    assert task is not None
    task.scope_controls = {**task.scope_controls, "allowed_paths": []}
    task.execution_plan = {**(task.execution_plan or {}), "files_likely_to_change": planned}
    db_session.commit()

    response = api_client.post(f"/api/v1/tasks/{task_id}/execute", json={})

    assert response.status_code == 422
    assert "allowed paths" in response.json()["detail"]
    assert model.payloads == []


def test_secret_after_a_form_feed_is_still_scanned() -> None:
    diff = f"--- a/a.c\n+++ b/a.c\n@@ -1 +1,2 @@\n a\n+\x0cghp_{'a' * 30}\n"
    assert [finding.pattern_name for finding in scan_diff_for_secrets(diff)] == ["github_token"]


@pytest.mark.parametrize("body", [{"error": {"code": 502}}, {"choices": []}, []])
@pytest.mark.parametrize(
    "provider",
    [
        OpenRouterModelProvider(api_key="k", model_name="m", timeout_seconds=5),
        OllamaModelProvider(base_url="http://ollama.test", model_name="m", timeout_seconds=5),
    ],
)
def test_server_wide_adapters_report_malformed_responses(
    monkeypatch: pytest.MonkeyPatch, provider, body
) -> None:  # type: ignore[no-untyped-def]
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    monkeypatch.setattr(
        "app.task_planner.httpx.AsyncClient", lambda **kwargs: real_client(transport=transport)
    )
    with pytest.raises(ProviderInvalidResponseError, match="without a message"):
        asyncio.run(provider.generate_plan_json(system_prompt="s", user_payload={}))


@pytest.mark.parametrize(
    ("task_seconds", "profile_seconds", "total"), [(600, 40, 30), (600, 60, 50), (600, 300, 90)]
)
def test_stalled_primary_always_leaves_time_for_a_fallback(
    task_seconds: int, profile_seconds: int, total: int
) -> None:
    limit, per_call = _model_time_limits(task_seconds, profile_seconds)
    assert limit == total
    assert per_call == total / 3
    assert limit - per_call >= 10
