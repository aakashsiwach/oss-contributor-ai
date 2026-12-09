"""Regression coverage for pipeline self-healing: no stuck, duplicated or lost stages."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.contribution_workflow_runner import (
    _recover_failed_task_for_coding,
    is_retryable_stage_error,
    record_workflow_stage_failure,
)
from app.github_client import GitHubRateLimitError
from app.models import (
    BackgroundJob,
    ContributionTask,
    ContributionWorkflow,
    TaskAuditEvent,
    WorkflowStageRun,
)
from app.workflow_orchestrator import (
    begin_stage,
    complete_stage,
    fail_stage,
    pause_workflow,
    recover_stalled_workflows,
    resume_workflow,
    retry_failed_stage,
    retry_workflow,
    start_workflow,
)


def _task(session, **overrides) -> ContributionTask:  # type: ignore[no-untyped-def]
    task = ContributionTask(
        repository_full_name="example/project",
        issue_number=17,
        github_url="https://github.com/example/project/issues/17",
        pinned_commit_sha="a" * 40,
        title="Fix a documented issue",
        task_description="A focused, reproducible change.",
        **overrides,
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def _started(session, policy: str = "autonomous_pr_submission"):  # type: ignore[no-untyped-def]
    task = _task(session)
    workflow, _ = start_workflow(session, task=task, owner_id=None, autonomy_policy=policy)
    return task, workflow


def _jobs(session) -> list[BackgroundJob]:  # type: ignore[no-untyped-def]
    session.expire_all()
    return list(session.query(BackgroundJob).order_by(BackgroundJob.created_at.asc()).all())


def _settle_first_job(session) -> None:  # type: ignore[no-untyped-def]
    job = session.query(BackgroundJob).one()
    job.status = "succeeded"
    session.commit()


def test_resume_while_stage_still_running_does_not_dispatch_duplicate(db_session) -> None:  # type: ignore[no-untyped-def]
    _task_row, workflow = _started(db_session)
    _settle_first_job(db_session)
    run = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)

    pause_workflow(db_session, workflow)
    resume_workflow(db_session, workflow)

    assert workflow.status == "running"
    assert [job for job in _jobs(db_session) if job.status == "queued"] == []
    complete_stage(db_session, workflow=workflow, run=run, output_data={})
    queued = [job for job in _jobs(db_session) if job.status == "queued"]
    assert [job.payload["stage"] for job in queued] == ["Understand"]


def test_checkpoint_honours_pause_written_by_another_session(  # type: ignore[no-untyped-def]
    db_session, session_factory
) -> None:
    _task_row, workflow = _started(db_session)
    _settle_first_job(db_session)
    run = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)

    with session_factory() as api_session:
        api_workflow = api_session.get(ContributionWorkflow, workflow.id)
        pause_workflow(api_session, api_workflow)

    # The worker's in-memory copy still says pause_requested=False.
    complete_stage(db_session, workflow=workflow, run=run, output_data={})

    assert workflow.status == "paused"
    assert workflow.current_stage == "Understand"
    assert [job for job in _jobs(db_session) if job.status == "queued"] == []


def test_retryable_stage_failure_backs_off_instead_of_hot_looping(db_session) -> None:  # type: ignore[no-untyped-def]
    _task_row, workflow = _started(db_session)
    _settle_first_job(db_session)
    run = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)

    fail_stage(db_session, workflow=workflow, run=run, error_detail="502", retryable=True)

    retry_job = next(job for job in _jobs(db_session) if job.status == "queued")
    run_after = retry_job.run_after
    if run_after.tzinfo is None:
        run_after = run_after.replace(tzinfo=UTC)
    assert run_after > datetime.now(UTC) + timedelta(seconds=5)
    assert workflow.status == "queued"


def test_supervisor_redispatches_workflow_whose_job_dead_lettered(db_session) -> None:  # type: ignore[no-untyped-def]
    _task_row, workflow = _started(db_session)
    job = db_session.query(BackgroundJob).one()
    job.status = "dead_letter"
    db_session.commit()

    recovered = recover_stalled_workflows(db_session, stale_after_seconds=0)

    assert recovered == [
        {"workflow_id": str(workflow.id), "stage": "Discover", "action": "redispatched"}
    ]
    queued = [job for job in _jobs(db_session) if job.status == "queued"]
    assert len(queued) == 1
    # Attempt 1's key is owned by the dead job, so a fresh attempt number is used.
    assert queued[0].payload["attempt"] == 2


@pytest.mark.parametrize("lease_state", ["missing", "expired"])
def test_supervisor_recovers_running_dispatch_without_a_live_lease(db_session, lease_state) -> None:  # type: ignore[no-untyped-def]
    _task_row, workflow = _started(db_session)
    job = db_session.query(BackgroundJob).one()
    job.status = "running"
    job.worker_id = "worker-that-disappeared"
    job.leased_until = (
        None if lease_state == "missing" else datetime.now(UTC) - timedelta(seconds=1)
    )
    db_session.commit()

    recovered = recover_stalled_workflows(db_session, stale_after_seconds=0)

    assert recovered == [
        {"workflow_id": str(workflow.id), "stage": "Discover", "action": "redispatched"}
    ]
    db_session.refresh(job)
    assert job.status == "dead_letter"
    assert job.worker_id is None
    assert job.leased_until is None
    queued = [item for item in _jobs(db_session) if item.status == "queued"]
    assert len(queued) == 1
    assert queued[0].payload["attempt"] == 2


def test_supervisor_keeps_running_dispatch_with_a_valid_lease(db_session) -> None:  # type: ignore[no-untyped-def]
    _task_row, workflow = _started(db_session)
    job = db_session.query(BackgroundJob).one()
    workflow.status = "running"
    job.status = "running"
    job.worker_id = "healthy-worker"
    job.leased_until = datetime.now(UTC) + timedelta(minutes=5)
    db_session.commit()

    recovered = recover_stalled_workflows(db_session, stale_after_seconds=0)

    assert recovered == []
    db_session.refresh(workflow)
    db_session.refresh(job)
    assert workflow.status == "running"
    assert job.status == "running"
    assert job.worker_id == "healthy-worker"


def test_supervisor_retries_orphaned_stage_within_budget_then_fails(db_session) -> None:  # type: ignore[no-untyped-def]
    _task_row, workflow = _started(db_session)
    workflow.max_retries = 1
    db_session.commit()
    for _ in range(2):
        job = next(job for job in _jobs(db_session) if job.status == "queued")
        run = begin_stage(
            db_session, workflow=workflow, stage="Discover", attempt=job.payload["attempt"]
        )
        job.status = "dead_letter"  # the worker died mid-stage
        db_session.commit()

        recover_stalled_workflows(db_session, stale_after_seconds=0)
        db_session.refresh(run)
        assert run.status == "failed"

    db_session.refresh(workflow)
    assert workflow.status == "failed"
    assert "worker was lost" in (workflow.last_error or "")
    assert [job for job in _jobs(db_session) if job.status == "queued"] == []


def test_supervisor_never_touches_paused_or_healthy_workflows(db_session) -> None:  # type: ignore[no-untyped-def]
    _task_row, healthy = _started(db_session)
    _other_task, paused = _started(db_session, policy="review_before_submit")
    paused_job = next(
        job for job in _jobs(db_session) if job.payload["workflow_id"] == str(paused.id)
    )
    paused_job.status = "succeeded"
    paused.status = "paused"
    db_session.commit()

    assert recover_stalled_workflows(db_session, stale_after_seconds=0) == []
    db_session.refresh(paused)
    db_session.refresh(healthy)
    assert paused.status == "paused"
    assert healthy.status == "queued"


def test_failed_validation_rewinds_to_develop_for_a_new_patch(db_session) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    _settle_first_job(db_session)
    workflow.current_stage = "Test"
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Test", attempt=1)
    task.state = "failed"
    db_session.commit()

    record_workflow_stage_failure(
        db_session,
        workflow=workflow,
        run=run,
        error=HTTPException(status_code=502, detail="Isolated sandbox validation failed."),
    )

    assert workflow.status == "queued"
    assert workflow.current_stage == "Develop"
    assert run.error_detail == "Isolated sandbox validation failed."
    queued = [job for job in _jobs(db_session) if job.status == "queued"]
    assert [job.payload["stage"] for job in queued] == ["Develop"]


def test_transient_model_timeout_uses_workflow_budget_not_coding_budget(db_session) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    task.retry_count = 1
    workflow.current_stage = "Develop"
    db_session.commit()
    _settle_first_job(db_session)
    run = begin_stage(db_session, workflow=workflow, stage="Develop", attempt=1)

    record_workflow_stage_failure(
        db_session,
        workflow=workflow,
        run=run,
        error=HTTPException(
            status_code=502,
            detail="Coding agent run failed: openrouter (model): did not finish within the time limit.",
        ),
    )

    db_session.refresh(task)
    db_session.refresh(workflow)
    assert task.retry_count == 1
    # A model execution failure is tracked by the coding-attempt budget, not twice
    # by the generic workflow retry budget.
    assert workflow.retry_count == 0
    assert workflow.status == "queued"
    assert workflow.current_stage == "Develop"


def test_develop_retry_recovers_failed_task_within_task_budget(db_session) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    task.state = "failed"
    task.execution_plan = {"recommended_action": "proceed"}
    task.patch_metadata = {"patch_sha256": "stale"}
    task.budget = {"max_retries": 1}
    task.coding_checkpoint = {
        "version": 1,
        "status": "sandbox_failed",
        "run_id": "vercel-recovered-run",
        "pinned_commit_sha": task.pinned_commit_sha,
        "allowed_paths": ["src/app.py"],
        "diff_text": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1 +1,2 @@\n old\n+new\n",
    }
    db_session.commit()

    _recover_failed_task_for_coding(db_session, task=task, workflow=workflow)

    assert task.state == "awaiting_execution"
    assert task.retry_count == 0
    assert task.patch_metadata is None
    assert task.coding_checkpoint["status"] == "sandbox_failed"
    assert task.coding_checkpoint["run_id"] == "vercel-recovered-run"

    task.state = "failed"
    db_session.commit()
    _recover_failed_task_for_coding(db_session, task=task, workflow=workflow)
    assert task.state == "awaiting_execution"
    assert task.retry_count == 0
    assert task.coding_checkpoint["diff_text"].endswith("+new\n")


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (httpx.ConnectError("boom"), True),
        (httpx.ReadTimeout("slow"), True),
        (TimeoutError(), True),
        (HTTPException(503, "Sandbox unavailable"), True),
        (HTTPException(429, "Sandbox quota reached; try later."), True),
        (HTTPException(429, "The task's configured model token budget is exhausted."), False),
        (
            HTTPException(
                502,
                "Coding agent run failed: openrouter (model): did not finish within the time limit.",
            ),
            True,
        ),
        (
            HTTPException(
                502,
                "Coding agent run failed: openrouter (model): temporarily unavailable.",
            ),
            True,
        ),
        (
            HTTPException(422, "Coding agent run failed: model returned invalid JSON."),
            False,
        ),
        (HTTPException(409, "Invalid transition"), False),
        (HTTPException(422, "Scope violation"), False),
        (ValueError("Issue qualification rejected this contribution opportunity."), False),
    ],
)
def test_stage_error_classification(error: BaseException, expected: bool) -> None:
    assert is_retryable_stage_error(error) is expected


async def test_worker_acknowledges_superseded_job_instead_of_dead_lettering(  # type: ignore[no-untyped-def]
    db_session,
) -> None:
    from app.worker import run_worker_once

    _task_row, workflow = _started(db_session)
    _settle_first_job(db_session)
    workflow.current_stage = "Understand"
    db_session.commit()
    stale = BackgroundJob(
        job_type="contribution_workflow",
        idempotency_key="superseded-discover-job",
        payload={"workflow_id": str(workflow.id), "stage": "Discover", "attempt": 9},
        max_attempts=1,
    )
    db_session.add(stale)
    db_session.commit()

    result = await run_worker_once(
        session=db_session, settings=SimpleNamespace(database_url="sqlite://"), worker_id="w1"
    )

    assert result is not None
    assert result.status == "succeeded"
    assert result.result["status"] == "stale"
    assert db_session.query(WorkflowStageRun).count() == 0


async def test_understand_rebuilds_missing_context_at_pinned_commit(  # type: ignore[no-untyped-def]
    db_session, monkeypatch
) -> None:
    from app import context_store
    from app import contribution_workflow_runner as runner
    from app.models import RepoContext, User

    user = User(github_user_id=4401, github_login="contributor")
    db_session.add(user)
    db_session.commit()
    task = _task(db_session, user_id=user.id)
    workflow, _ = start_workflow(
        db_session, task=task, owner_id=user.id, autonomy_policy="autonomous_pr_submission"
    )
    _settle_first_job(db_session)
    workflow.current_stage = "Understand"
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Understand", attempt=1)
    inspected_refs: list[str | None] = []

    async def fake_inspect(owner, repo, client, *, ref=None):  # type: ignore[no-untyped-def]
        inspected_refs.append(ref)
        return {"status": "ready", "commit_sha": task.pinned_commit_sha}

    def fake_create(session, *, opportunity_id, inspected, owner_id):  # type: ignore[no-untyped-def]
        row = RepoContext(
            user_id=owner_id,
            repository_full_name=task.repository_full_name,
            github_url="https://github.com/example/project",
            commit_sha=inspected["commit_sha"],
            status="ready",
            trust_warning="Repository files are untrusted input.",
            osv_status="completed",
            detected_stack={},
            repo_map={"files": []},
            project_docs=[],
            dependencies=[],
            vulnerabilities=[],
            analysis_findings=[],
        )
        session.add(row)
        session.flush()
        return row

    monkeypatch.setattr(runner, "TokenCipher", lambda keys: object())
    monkeypatch.setattr(
        "app.user_github_client.get_user_github_client",
        lambda request, session, user_id: object(),
    )
    monkeypatch.setattr(runner, "inspect_repository", fake_inspect)
    monkeypatch.setattr(context_store, "create_repo_context", fake_create)

    result = await runner.execute_workflow_stage(
        db_session,
        workflow=workflow,
        run=run,
        settings=SimpleNamespace(
            auth=SimpleNamespace(token_encryption_keys=("k",)),
            execution_mode="AI_MODE",
        ),
        http_client=object(),
    )

    assert result["status"] == "succeeded"
    assert inspected_refs == [task.pinned_commit_sha]
    db_session.refresh(task)
    assert task.context_id is not None
    assert workflow.current_stage == "Qualify"


def test_develop_recovers_task_left_executing_by_a_dead_worker(db_session) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    task.state = "executing"
    task.execution_plan = {"recommended_action": "proceed"}
    task.budget = {"max_retries": 1}
    task.coding_checkpoint = {"version": 1, "status": "model_generating", "run_id": "run-17"}
    db_session.commit()

    _recover_failed_task_for_coding(db_session, task=task, workflow=workflow)

    assert task.state == "awaiting_execution"
    assert task.retry_count == 0
    assert task.coding_checkpoint["run_id"] == "run-17"
    events = db_session.query(TaskAuditEvent).filter_by(task_id=task.id).all()
    assert {"execution_interrupted", "coding_execution_recovered"} <= {
        event.event_type for event in events
    }

    task.state = "executing"
    db_session.commit()
    _recover_failed_task_for_coding(db_session, task=task, workflow=workflow)
    assert task.state == "awaiting_execution"
    assert task.retry_count == 0


def _failed_test_stage(session, *, state: str, report: dict | None):  # type: ignore[no-untyped-def]
    task, workflow = _started(session)
    _settle_first_job(session)
    workflow.current_stage = "Test"
    task.state = state
    task.execution_plan = {"recommended_action": "proceed"}
    task.patch_metadata = {"patch_sha256": "old"}
    task.validation_results = report
    task.retry_count = 2
    session.commit()
    run = begin_stage(session, workflow=workflow, stage="Test", attempt=1)
    fail_stage(session, workflow=workflow, run=run, error_detail="failed", retryable=False)
    return task, workflow


@pytest.mark.parametrize("retry", [retry_failed_stage, retry_workflow])
@pytest.mark.parametrize(
    "state", ["awaiting_review", "revision_requested", "failed", "executing", "awaiting_execution"]
)
def test_manual_retry_of_failed_validation_develops_a_new_patch(db_session, state, retry) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _failed_test_stage(
        db_session, state=state, report={"overall_status": "failed"}
    )

    retry(db_session, workflow)

    db_session.refresh(task)
    assert workflow.status == "queued"
    assert workflow.current_stage == "Develop"
    assert task.state == "awaiting_execution"
    assert task.patch_metadata is None
    assert task.validation_results is None
    assert task.retry_count == 0
    queued = [job for job in _jobs(db_session) if job.status == "queued"]
    assert [job.payload["stage"] for job in queued] == ["Develop"]


@pytest.mark.parametrize(
    ("state", "report"),
    [
        ("validating", None),
        ("awaiting_review", {"overall_status": "passed"}),
        ("approved", {"overall_status": "failed"}),
    ],
)
def test_manual_test_retry_keeps_a_patch_that_is_still_usable(db_session, state, report) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _failed_test_stage(db_session, state=state, report=report)

    retry_failed_stage(db_session, workflow)

    db_session.refresh(task)
    assert workflow.current_stage == "Test"
    assert task.state == state
    assert task.patch_metadata == {"patch_sha256": "old"}


@pytest.mark.parametrize(("retry_after", "expected_delay"), [(2400, 2400), (None, 60)])
def test_wrapped_github_rate_limit_waits_without_spending_retries(  # type: ignore[no-untyped-def]
    db_session, retry_after, expected_delay
) -> None:
    _task_row, workflow = _started(db_session)
    _settle_first_job(db_session)
    workflow.retry_count = workflow.max_retries
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)
    # Route handlers re-raise GitHub errors this way: ``raise HTTPException(...) from exc``.
    error = HTTPException(status_code=429, detail="GitHub API rate limit exceeded.")
    error.__cause__ = GitHubRateLimitError("limited", retry_after=retry_after)
    before = datetime.now(UTC)

    record_workflow_stage_failure(db_session, workflow=workflow, run=run, error=error)

    assert workflow.status == "queued"
    assert workflow.retry_count == workflow.max_retries
    run_after = next(job for job in _jobs(db_session) if job.status == "queued").run_after
    if run_after.tzinfo is None:
        run_after = run_after.replace(tzinfo=UTC)
    assert abs((run_after - before).total_seconds() - expected_delay) < 30


def test_github_outage_during_a_repair_rewinds_to_develop(db_session) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    _settle_first_job(db_session)
    workflow.current_stage = "Test"
    # The self-heal loop commits this state before it asks for a repaired patch.
    task.state = "awaiting_execution"
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Test", attempt=1)
    error = HTTPException(status_code=502, detail="Could not read the source files.")

    record_workflow_stage_failure(db_session, workflow=workflow, run=run, error=error)

    assert workflow.status == "queued"
    assert workflow.current_stage == "Develop"


def test_develop_model_timeout_uses_coding_budget_not_workflow_retry_budget(
    db_session,
) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    _settle_first_job(db_session)
    workflow.current_stage = "Develop"
    workflow.retry_count = 1
    task.state = "failed"
    task.execution_plan = {"recommended_action": "proceed"}
    task.retry_count = 1
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Develop", attempt=14)

    record_workflow_stage_failure(
        db_session,
        workflow=workflow,
        run=run,
        error=HTTPException(
            status_code=502,
            detail="Coding agent run failed: openrouter (model-free): did not finish within the time limit.",
        ),
    )

    assert workflow.status == "queued"
    assert workflow.retry_count == 1
    assert run.status == "failed"
    assert run.error_detail is not None and "Coding agent run failed" in run.error_detail
    queued = [job for job in _jobs(db_session) if job.status == "queued"]
    assert [job.payload["stage"] for job in queued] == ["Develop"]
    assert task.retry_count == 1


def test_develop_source_read_failure_uses_workflow_retry_not_coding_budget(db_session) -> None:  # type: ignore[no-untyped-def]
    task, workflow = _started(db_session)
    _settle_first_job(db_session)
    workflow.current_stage = "Develop"
    workflow.retry_count = 0
    task.state = "failed"
    task.execution_plan = {"recommended_action": "proceed"}
    task.retry_count = 0
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Develop", attempt=15)

    record_workflow_stage_failure(
        db_session,
        workflow=workflow,
        run=run,
        error=HTTPException(
            status_code=502, detail="Could not read the source files: GitHub unavailable."
        ),
    )

    assert workflow.status == "queued"
    assert workflow.retry_count == 1
    assert task.retry_count == 0
