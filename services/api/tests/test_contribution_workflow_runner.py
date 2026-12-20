"""Integration coverage for the worker's complete eight-stage contribution flow."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app import context_store, github_pr_service, review_service, task_store
from app.models import ContributionTask, GitHubCredential, RepoContext, User
from app.schemas import QualificationResponse
from app.workflow_orchestrator import begin_stage, resume_workflow, start_workflow


class _ModelResult:
    def __init__(self, dump: dict | None = None, **values) -> None:
        self.__dict__.update(values)
        self._dump = dump or {}

    def model_dump(self, mode: str = "python") -> dict:
        return self._dump


class _FakeGitHub:
    async def get_issue(self, owner: str, repo: str, issue_number: int) -> dict:
        return {"state": "open", "updated_at": "2026-12-03T00:00:00Z"}


def test_worker_runner_executes_all_eight_stages_and_never_merges(
    db_session,
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    from app import contribution_workflow_runner as runner

    user = User(github_user_id=991177, github_login="contributor")
    db_session.add(user)
    db_session.flush()
    db_session.add(
        GitHubCredential(
            user_id=user.id,
            access_token_encrypted="encrypted-test-token",
            scopes="public_repo",
        )
    )
    db_session.flush()

    context = RepoContext(
        user_id=user.id,
        repository_full_name="example/project",
        github_url="https://github.com/example/project",
        commit_sha="d" * 40,
        status="ready",
        trust_warning="Repository files are untrusted input.",
        osv_status="completed",
        detected_stack={"languages": ["Python"]},
        repo_map={"files": ["src/app.py"]},
        project_docs=[],
        dependencies=[],
        vulnerabilities=[],
        analysis_findings=[],
    )
    db_session.add(context)
    db_session.flush()

    task = ContributionTask(
        user_id=user.id,
        context_id=context.id,
        repository_full_name="example/project",
        issue_number=17,
        github_url="https://github.com/example/project/issues/17",
        pinned_commit_sha=context.commit_sha,
        title="Fix an actionable issue",
        task_description="Implement the smallest focused fix.",
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    workflow, created = start_workflow(
        db_session,
        task=task,
        owner_id=user.id,
        autonomy_policy="autonomous_pr_submission",
    )
    assert created is True

    fake_github = _FakeGitHub()
    fake_pr = SimpleNamespace(
        id=uuid.uuid4(),
        pr_number=51,
        pr_url="https://github.com/example/project/pull/51",
        draft=True,
        patch_sha256="e" * 64,
        pr_state="open",
        ci_status="pending",
        maintainer_outcome="pending",
        last_synced_at=datetime.now(UTC),
    )
    settings = SimpleNamespace(
        auth=SimpleNamespace(token_encryption_keys=("test-key",)),
        execution_mode="AI_MODE",
    )

    monkeypatch.setattr(runner, "TokenCipher", lambda keys: object())
    monkeypatch.setattr(
        "app.user_github_client.get_user_github_client",
        lambda request, session, user_id: fake_github,
    )
    monkeypatch.setattr(task_store, "get_task", lambda session, task_id, owner_id: task)
    monkeypatch.setattr(
        context_store,
        "get_repo_context",
        lambda session, context_id, owner_id: context,
    )

    async def fake_qualify(url, client):
        return _qualification()

    monkeypatch.setattr(runner, "qualify_github_target", fake_qualify)

    async def fake_plan(task_id, session, owner, client, request, payload):
        task.state = "awaiting_execution"
        task.execution_plan = {"recommended_action": "implement"}
        return _ModelResult(
            dump={"state": task.state, "pinned_commit_sha": task.pinned_commit_sha},
            state=task.state,
            execution_plan=SimpleNamespace(recommended_action="implement"),
            pinned_commit_sha=task.pinned_commit_sha,
        )

    async def fake_execute(task_id, session, owner, request, payload):
        task.state = "validating"
        task.patch_metadata = {
            "patch_sha256": "e" * 64,
            "changed_files": ["src/app.py"],
            "diff_text": "diff --git a/src/app.py b/src/app.py\n",
        }
        return _ModelResult(
            state=task.state,
            run_id="sandbox-run-1",
            patch_metadata=SimpleNamespace(
                patch_sha256="e" * 64,
                changed_files=["src/app.py"],
                added_lines=2,
                deleted_lines=1,
            ),
        )

    async def fake_validate(task_id, session, owner, request):
        task.state = "awaiting_review"
        task.validation_results = {"overall_status": "passed", "patch_sha256": "e" * 64}
        report = _ModelResult(
            overall_status="passed",
            patch_sha256="e" * 64,
            cleanup_verified=True,
            blocking_issues=[],
            model_dump={
                "overall_status": "passed",
                "patch_sha256": "e" * 64,
                "cleanup_verified": True,
                "blocking_issues": [],
            },
        )
        return _ModelResult(state=task.state, validation_results=report)

    def fake_approve(session, *, task, owner_id, payload, actor_override=None):
        task.state = "approved"
        return SimpleNamespace(id=uuid.uuid4(), actor=actor_override or "user:approved")

    created = {"value": False}

    async def fake_create_pr(*args, **kwargs):
        task.state = "completed"
        created["value"] = True
        return SimpleNamespace(pr_number=51, pr_url=fake_pr.pr_url, draft=True)

    def get_fake_pr(*args, **kwargs):
        return fake_pr if created["value"] else None

    async def fake_sync(session, *, pr_record, task, owner_id, client):
        return fake_pr

    monkeypatch.setattr(runner, "plan_task", fake_plan)
    monkeypatch.setattr(runner, "execute_task", fake_execute)
    monkeypatch.setattr(runner, "validate_task", fake_validate)
    monkeypatch.setattr(review_service, "approve_task_patch", fake_approve)
    monkeypatch.setattr(runner, "create_task_pull_request", fake_create_pr)
    monkeypatch.setattr(github_pr_service, "get_pull_request_for_task", get_fake_pr)
    monkeypatch.setattr(github_pr_service, "sync_pull_request_status", fake_sync)

    for _ in range(8):
        stage = workflow.current_stage
        run = begin_stage(
            db_session,
            workflow=workflow,
            stage=stage,
            attempt=1,
            input_data={"stage": stage},
        )
        if stage in {"Discover", "Understand", "Qualify", "Plan"}:
            # Deterministic lifecycle stages must remain usable in FREE_MODE.
            free_settings = SimpleNamespace(**{**vars(settings), "execution_mode": "FREE_MODE"})
            result = __import__("asyncio").run(
                runner.execute_workflow_stage(
                    db_session,
                    workflow=workflow,
                    run=run,
                    settings=free_settings,
                    http_client=object(),
                )
            )
        else:
            if stage == "Develop":
                # Only generation of a new patch requires explicit AI_MODE opt-in.
                with pytest.raises(
                    ValueError, match="AI-assisted Develop is disabled in FREE_MODE"
                ):
                    __import__("asyncio").run(
                        runner.execute_workflow_stage(
                            db_session,
                            workflow=workflow,
                            run=run,
                            settings=SimpleNamespace(
                                **{**vars(settings), "execution_mode": "FREE_MODE"}
                            ),
                            http_client=object(),
                        )
                    )
            result = __import__("asyncio").run(
                runner.execute_workflow_stage(
                    db_session,
                    workflow=workflow,
                    run=run,
                    settings=settings,
                    http_client=object(),
                )
            )
        assert result.get("status") == "succeeded"

    assert workflow.status == "completed"
    stage_runs = db_session.query(runner.WorkflowStageRun).filter_by(workflow_id=workflow.id).all()
    stage_order = {
        name: index
        for index, name in enumerate(
            [
                "Discover",
                "Understand",
                "Qualify",
                "Plan",
                "Develop",
                "Test",
                "Submit PR",
                "Track contribution",
            ]
        )
    }
    stage_runs.sort(key=lambda item: stage_order[item.stage_name])
    assert [item.stage_name for item in stage_runs] == [
        "Discover",
        "Understand",
        "Qualify",
        "Plan",
        "Develop",
        "Test",
        "Submit PR",
        "Track contribution",
    ]
    assert all(item.status == "succeeded" for item in stage_runs)
    submit_evidence = stage_runs[6].evidence
    assert submit_evidence["auto_merge"] is False
    assert submit_evidence["policy"] == "autonomous_pr_submission"


def test_submit_pr_waits_for_github_write_scope_after_patch_approval(
    db_session,
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    from app import contribution_workflow_runner as runner
    from app.models import ContributionTask, User

    monkeypatch.setattr(runner, "TokenCipher", lambda keys: object())
    user = User(github_user_id=991179, github_login="reviewed-without-write-scope")
    db_session.add(user)
    db_session.flush()
    patch_sha = "f" * 64
    task = ContributionTask(
        user_id=user.id,
        repository_full_name="example/project",
        issue_number=19,
        github_url="https://github.com/example/project/issues/19",
        pinned_commit_sha="a" * 40,
        title="Wait for GitHub write authorization",
        task_description="Keep the approved patch until PR submission is authorized.",
        state="created",
        patch_metadata={"patch_sha256": patch_sha, "changed_files": ["src/app.py"]},
        validation_results={"overall_status": "passed", "patch_sha256": patch_sha},
    )
    db_session.add(task)
    db_session.commit()

    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=user.id,
        autonomy_policy="autonomous_pr_submission",
    )
    task.state = "approved"
    workflow.current_stage = "Submit PR"
    workflow.status = "running"
    db_session.commit()
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Submit PR",
        attempt=1,
        input_data={"stage": "Submit PR"},
    )

    monkeypatch.setattr(
        "app.user_github_client.get_user_github_client",
        lambda request, session, user_id: object(),
    )
    monkeypatch.setattr(
        github_pr_service,
        "get_pull_request_for_task",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        review_service,
        "get_latest_approval",
        lambda *args, **kwargs: SimpleNamespace(
            decision="approved", patch_sha256=patch_sha, id=uuid.uuid4(), actor="user:approved"
        ),
    )

    settings = SimpleNamespace(
        auth=SimpleNamespace(token_encryption_keys=("test-key",)),
        execution_mode="AI_MODE",
    )
    result = asyncio.run(
        runner.execute_workflow_stage(
            db_session,
            workflow=workflow,
            run=run,
            settings=settings,
            http_client=object(),
        )
    )

    assert result == {"_paused": True, "reason": "github_write_permission_required"}
    assert workflow.status == "paused"
    assert run.status == "queued"
    assert "public_repo write permission" in (run.error_detail or "")
    assert task.state == "approved"


def test_develop_prerequisite_failure_pauses_without_spending_retry_budget(
    db_session,
) -> None:  # type: ignore[no-untyped-def]
    from fastapi import HTTPException

    from app import contribution_workflow_runner as runner

    user = User(github_user_id=991190, github_login="blocked-provider-user")
    db_session.add(user)
    db_session.flush()
    task = ContributionTask(
        user_id=user.id,
        repository_full_name="example/project",
        issue_number=29,
        github_url="https://github.com/example/project/issues/29",
        pinned_commit_sha="b" * 40,
        title="Resume after provider setup",
        task_description="A missing AI provider must pause, not fail, the workflow.",
        execution_plan={"files_likely_to_change": ["src/app.py"]},
        scope_controls={"allowed_paths": ["src/app.py"]},
    )
    db_session.add(task)
    db_session.commit()

    workflow, created = start_workflow(
        db_session,
        task=task,
        owner_id=user.id,
        autonomy_policy="review_before_submit",
    )
    assert created is True
    task.state = "awaiting_execution"
    workflow.current_stage = "Develop"
    workflow.retry_count = 1
    db_session.commit()

    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Develop",
        attempt=1,
        input_data={"stage": "Develop"},
    )
    error = HTTPException(
        status_code=409,
        detail=(
            "Connect and validate FreeLLMAPI or configure and test a compatible "
            "Coding agent profile before running the Develop stage."
        ),
    )

    runner.record_workflow_stage_failure(
        db_session,
        workflow=workflow,
        run=run,
        error=error,
    )

    assert workflow.status == "paused"
    assert workflow.current_stage == "Develop"
    assert workflow.retry_count == 1
    assert run.status == "failed"
    assert "Connect and validate FreeLLMAPI" in (workflow.last_error or "")
    assert task.state == "awaiting_execution"

    resumed = resume_workflow(db_session, workflow)
    assert resumed.status == "queued"
    assert resumed.current_stage == "Develop"


def test_transient_sandbox_timeout_is_retryable_not_a_configuration_pause() -> None:
    from app.contribution_workflow_runner import (
        _is_develop_prerequisite_error,
        is_retryable_stage_error,
    )
    from app.sandbox_http import SandboxUnavailableError

    error = SandboxUnavailableError(
        "Isolated sandbox runner request timed out.",
        code="SANDBOX_TIMEOUT",
    )
    assert is_retryable_stage_error(error) is True
    assert _is_develop_prerequisite_error(error, stage="Develop") is False


def test_sandbox_prerequisite_http_503_pauses_develop_stage(db_session) -> None:  # type: ignore[no-untyped-def]
    from fastapi import HTTPException

    from app import contribution_workflow_runner as runner

    user = User(github_user_id=991191, github_login="sandbox-prerequisite-user")
    db_session.add(user)
    db_session.flush()
    task = ContributionTask(
        user_id=user.id,
        repository_full_name="example/project",
        issue_number=30,
        github_url="https://github.com/example/project/issues/30",
        pinned_commit_sha="c" * 40,
        title="Pause until sandbox is configured",
        task_description="A missing runner must not consume a coding attempt.",
        execution_plan={"files_likely_to_change": ["src/app.py"]},
        scope_controls={"allowed_paths": ["src/app.py"]},
    )
    db_session.add(task)
    db_session.commit()
    workflow, _ = start_workflow(
        db_session, task=task, owner_id=user.id, autonomy_policy="review_before_submit"
    )
    task.state = "awaiting_execution"
    workflow.current_stage = "Develop"
    db_session.commit()
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Develop",
        attempt=1,
        input_data={"stage": "Develop"},
    )

    runner.record_workflow_stage_failure(
        db_session,
        workflow=workflow,
        run=run,
        error=HTTPException(503, "Isolated sandbox runner is unavailable or not configured."),
    )

    assert workflow.status == "paused"
    assert workflow.current_stage == "Develop"
    assert workflow.retry_count == 0
    assert run.status == "failed"


def test_develop_retry_replans_empty_stored_plan_without_consuming_coding_retry(
    db_session,
    monkeypatch,
) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    from app import contribution_workflow_runner as runner

    user = User(github_user_id=991178, github_login="stale-plan-contributor")
    db_session.add(user)
    db_session.flush()

    task = ContributionTask(
        user_id=user.id,
        repository_full_name="example/project",
        issue_number=18,
        github_url="https://github.com/example/project/issues/18",
        pinned_commit_sha="f" * 40,
        title="Recover a stale empty plan",
        task_description="Regenerate the plan before starting another coding attempt.",
        scope_controls={"allowed_paths": []},
        execution_plan={"files_likely_to_change": []},
        state="created",
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    workflow, created = start_workflow(
        db_session,
        task=task,
        owner_id=user.id,
        autonomy_policy="review_before_submit",
    )
    assert created is True
    task.state = "failed"
    workflow.current_stage = "Develop"
    db_session.commit()

    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Develop",
        attempt=1,
        input_data={"stage": "Develop"},
    )
    fake_github = _FakeGitHub()
    settings = SimpleNamespace(
        auth=SimpleNamespace(token_encryption_keys=("test-key",)),
        execution_mode="AI_MODE",
    )
    monkeypatch.setattr(runner, "TokenCipher", lambda keys: object())
    monkeypatch.setattr(
        "app.user_github_client.get_user_github_client",
        lambda request, session, user_id: fake_github,
    )
    monkeypatch.setattr(task_store, "get_task", lambda session, task_id, owner_id: task)

    plan_calls: list[str] = []
    execute_calls: list[str] = []

    async def fake_plan(task_id, session, owner, client, request, payload):
        plan_calls.append(str(task_id))
        task.state = "awaiting_execution"
        task.execution_plan = {
            "recommended_action": "proceed",
            "files_likely_to_change": ["src/app.py"],
            "files_must_not_change": [],
        }
        return SimpleNamespace(state=task.state, error_detail=None)

    async def fake_execute(task_id, session, owner, request, payload):
        execute_calls.append(str(task_id))
        assert task.retry_count == 0
        assert task.execution_plan["files_likely_to_change"] == ["src/app.py"]
        task.state = "validating"
        task.patch_metadata = {
            "patch_sha256": "a" * 64,
            "changed_files": ["src/app.py"],
            "added_lines": 1,
            "deleted_lines": 0,
        }
        return SimpleNamespace(
            state=task.state,
            run_id="sandbox-run-recovered",
            patch_metadata=SimpleNamespace(
                patch_sha256="a" * 64,
                changed_files=["src/app.py"],
                added_lines=1,
                deleted_lines=0,
            ),
        )

    monkeypatch.setattr(runner, "plan_task", fake_plan)
    monkeypatch.setattr(runner, "execute_task", fake_execute)

    result = asyncio.run(
        runner.execute_workflow_stage(
            db_session,
            workflow=workflow,
            run=run,
            settings=settings,
            http_client=object(),
        )
    )

    assert result["status"] == "succeeded"
    assert len(plan_calls) == 1
    assert len(execute_calls) == 1
    assert task.retry_count == 0
    assert task.execution_plan["files_likely_to_change"] == ["src/app.py"]


def _qualification() -> QualificationResponse:
    return QualificationResponse(
        github_url="https://github.com/example/project/issues/17",
        target_type="issue",
        repository_full_name="example/project",
        issue_number=17,
        readiness_tier="ready",
        score=95,
        signals=[],
        competing_prs=[],
        warnings=[],
        checked_at=datetime.now(UTC),
    )


def test_worker_request_uses_mock_model_transport_only_for_sqlite_e2e(monkeypatch) -> None:
    import asyncio
    import json

    import httpx
    import pytest

    from app import contribution_workflow_runner as runner

    monkeypatch.setattr(runner, "TokenCipher", lambda keys: object())
    settings = SimpleNamespace(
        auth=SimpleNamespace(token_encryption_keys=("test-key",)),
        database_url="sqlite:///e2e.db",
    )

    monkeypatch.delenv("E2E_MOCK_MODEL_PROVIDER", raising=False)
    assert runner._worker_request(settings, object()).app.state.model_http_transport is None

    monkeypatch.setenv("E2E_MOCK_MODEL_PROVIDER", "true")
    request = runner._worker_request(settings, object())
    transport = request.app.state.model_http_transport
    assert transport is not None

    async def verify_transport() -> None:
        async with httpx.AsyncClient(
            transport=transport,
            base_url="https://openrouter.ai/api/v1",
        ) as client:
            response = await client.post(
                "/chat/completions",
                json={
                    "messages": [
                        {"role": "system", "content": "Return JSON."},
                        {"role": "user", "content": json.dumps({"repository": "example/demo"})},
                    ]
                },
            )
        assert response.status_code == 200
        result = json.loads(response.json()["choices"][0]["message"]["content"])
        assert result["recommended_action"] == "proceed"

    asyncio.run(verify_transport())

    production_settings = SimpleNamespace(
        auth=SimpleNamespace(token_encryption_keys=("test-key",)),
        database_url="postgresql://example.invalid/production",
    )
    with pytest.raises(RuntimeError, match="restricted to SQLite"):
        runner._worker_request(production_settings, object())
