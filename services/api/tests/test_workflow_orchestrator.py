"""Tests for durable eight-stage workflow checkpoints and recovery."""

from datetime import UTC, datetime, timedelta

import pytest

from app.job_queue import claim_next_job, enqueue_job, mark_job_rate_limited
from app.models import BackgroundJob, ContributionTask, TaskAuditEvent
from app.workflow_orchestrator import (
    LIFECYCLE_STAGES,
    begin_stage,
    cancel_workflow,
    complete_stage,
    fail_stage,
    get_workflow,
    list_stage_runs,
    pause_workflow,
    resume_workflow,
    retry_failed_stage,
    retry_workflow,
    start_workflow,
)


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _task(session) -> ContributionTask:  # type: ignore[no-untyped-def]
    task = ContributionTask(
        repository_full_name="example/project",
        issue_number=17,
        github_url="https://github.com/example/project/issues/17",
        pinned_commit_sha="a" * 40,
        title="Fix a documented issue",
        task_description="A focused, reproducible change.",
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def test_workflow_start_is_idempotent_and_persists_first_job(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)

    workflow, created = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )
    replay, replay_created = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )

    assert created is True
    assert replay_created is False
    assert replay.id == workflow.id
    assert workflow.status == "queued"
    assert workflow.current_stage == "Discover"
    assert workflow.autonomy_policy == "autonomous_pr_submission"
    jobs = list(db_session.query(BackgroundJob).all())
    assert len(jobs) == 1
    assert jobs[0].job_type == "contribution_workflow"
    # The dashboard links job rows to their task through this payload field.
    assert jobs[0].payload["task_id"] == str(workflow.task_id)
    assert jobs[0].payload["stage"] == "Discover"
    assert jobs[0].payload["handoff"]["contract_version"] == "1"
    assert jobs[0].payload["handoff"]["executor"] == "platform_discovery"
    assert jobs[0].payload["handoff"]["handoff_reason"] == "initial_dispatch"
    assert jobs[0].payload["handoff"]["task_id"] == str(task.id)
    assert jobs[0].payload["handoff"]["workflow_id"] == str(workflow.id)
    assert jobs[0].payload["handoff"]["handoff_id"]


def test_stage_completion_persists_handoff_completion_evidence(db_session) -> None:  # type: ignore[no-untyped-def]
    from app.handoff_contracts import StageHandoff

    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
        handoff_id="workflow-test-0001",
    )
    job = db_session.query(BackgroundJob).one()
    handoff = StageHandoff.model_validate(job.payload["handoff"])
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Discover",
        attempt=1,
        input_data={
            "task_id": str(task.id),
            "correlation_id": workflow.correlation_id,
            "handoff": handoff.model_dump(mode="json"),
        },
    )
    handoff = handoff.model_copy(update={"stage_run_id": run.id})
    run.input_data = {**run.input_data, "handoff": handoff.model_dump(mode="json")}
    db_session.commit()

    complete_stage(
        db_session,
        workflow=workflow,
        run=run,
        output_data={"issue_state": "open"},
        evidence={"source_verified": True},
    )

    completion = run.evidence["handoff_completion"]
    assert completion["contract_version"] == "1"
    assert completion["task_id"] == str(task.id)
    assert completion["workflow_id"] == str(workflow.id)
    assert completion["stage_run_id"] == str(run.id)
    assert completion["handoff_id"] == handoff.handoff_id
    assert completion["stage"] == "Discover"
    assert completion["status"] == "succeeded"
    assert run.evidence["source_verified"] is True


def test_stage_checkpoints_advance_and_pause_resume_safely(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
    )
    initial_job = db_session.query(BackgroundJob).one()
    initial_job.status = "succeeded"
    db_session.commit()
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Discover",
        attempt=1,
        input_data={"issue_number": 17},
    )
    complete_stage(
        db_session,
        workflow=workflow,
        run=run,
        output_data={"issue_state": "open"},
        evidence={"source_verified": True},
    )

    assert run.status == "succeeded"
    assert run.evidence["source_verified"] is True
    assert workflow.current_stage == "Understand"
    assert workflow.status == "queued"

    pause_workflow(db_session, workflow)
    assert workflow.status == "paused"
    resume_workflow(db_session, workflow)
    assert workflow.status == "queued"
    assert workflow.pause_requested is False
    stage_runs = list_stage_runs(db_session, workflow.id)
    assert [run.status for run in stage_runs] == ["succeeded", "cancelled"]
    jobs = list(db_session.query(BackgroundJob).all())
    assert len(jobs) == 3
    assert sum(job.status == "cancelled" for job in jobs) == 1
    assert sum(job.status == "queued" for job in jobs) == 1


def test_pause_requested_during_a_stage_stops_at_next_checkpoint(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Discover",
        attempt=1,
    )
    pause_workflow(db_session, workflow)
    complete_stage(
        db_session,
        workflow=workflow,
        run=run,
        output_data={"verified": True},
    )

    assert workflow.status == "paused"
    assert workflow.current_stage == "Understand"
    assert len(list(db_session.query(BackgroundJob).all())) == 1


def test_retryable_stage_failure_creates_a_new_attempt(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Discover",
        attempt=1,
    )
    fail_stage(
        db_session,
        workflow=workflow,
        run=run,
        error_detail="Temporary GitHub outage",
        retryable=True,
    )

    assert run.status == "failed"
    assert workflow.status == "queued"
    assert workflow.retry_count == 1
    assert len(list(db_session.query(BackgroundJob).all())) == 2


def test_workflow_rejects_invalid_policy_and_cancels_active_stage(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    try:
        start_workflow(
            db_session,
            task=task,
            owner_id=None,
            autonomy_policy="auto_merge",
        )
    except ValueError as exc:
        assert "Unsupported" in str(exc)
    else:
        raise AssertionError("Unsupported autonomy policy was accepted.")

    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
    )
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage=LIFECYCLE_STAGES[0],
        attempt=1,
    )
    cancel_workflow(db_session, workflow)
    assert workflow.status == "running"
    assert workflow.cancel_requested is True
    assert run.status == "running"
    complete_stage(
        db_session,
        workflow=workflow,
        run=run,
        output_data={"completed_before_cancel_boundary": True},
    )
    assert workflow.status == "cancelled"
    assert run.status == "succeeded"
    assert get_workflow(db_session, task_id=task.id, owner_id=None) is workflow


def test_expired_worker_lease_is_reclaimed(db_session) -> None:  # type: ignore[no-untyped-def]
    job = BackgroundJob(
        job_type="contribution_workflow",
        idempotency_key="expired-workflow-job",
        status="running",
        payload={"workflow_id": "not-used"},
        attempts=1,
        max_attempts=3,
        leased_until=datetime.now(UTC) - timedelta(seconds=5),
        worker_id="dead-worker",
    )
    db_session.add(job)
    db_session.commit()

    claimed = claim_next_job(db_session, worker_id="replacement-worker")

    assert claimed is not None
    assert claimed.id == job.id
    assert claimed.status == "running"
    assert claimed.worker_id == "replacement-worker"
    assert claimed.attempts == 2
    assert claimed.leased_until is not None


def test_failed_workflow_can_be_explicitly_retried(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )
    initial_job = db_session.query(BackgroundJob).one()
    initial_job.status = "succeeded"
    db_session.commit()
    run = begin_stage(
        db_session,
        workflow=workflow,
        stage="Discover",
        attempt=1,
    )
    fail_stage(
        db_session,
        workflow=workflow,
        run=run,
        error_detail="Repository temporarily unavailable",
        retryable=False,
    )
    assert workflow.status == "failed"

    retry_workflow(db_session, workflow)

    assert workflow.status == "queued"
    assert workflow.retry_count == 0
    jobs = list(db_session.query(BackgroundJob).all())
    assert len(jobs) == 2
    assert any(job.status == "queued" and job.payload["attempt"] == 2 for job in jobs)


def test_manual_retry_requeues_only_failed_checkpoint(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )
    first = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)
    complete_stage(db_session, workflow=workflow, run=first, output_data={"verified": True})
    second = begin_stage(db_session, workflow=workflow, stage="Understand", attempt=1)
    fail_stage(
        db_session,
        workflow=workflow,
        run=second,
        error_detail="Permanent failure after automatic retries",
        retryable=False,
    )

    retry_failed_stage(db_session, workflow)

    assert workflow.status == "queued"
    assert workflow.current_stage == "Understand"
    assert workflow.last_error is None
    runs = list_stage_runs(db_session, workflow.id)
    assert [(run.stage_name, run.attempt, run.status) for run in runs] == [
        ("Discover", 1, "succeeded"),
        ("Understand", 1, "failed"),
    ]
    jobs = list(db_session.query(BackgroundJob).all())
    assert jobs[-1].payload["stage"] == "Understand"
    assert jobs[-1].payload["attempt"] == 2


@pytest.mark.parametrize("retry", [retry_failed_stage, retry_workflow])
def test_manual_develop_retry_resets_exhausted_task_budget_with_audit(db_session, retry) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="autonomous_pr_submission",
    )
    initial_job = db_session.query(BackgroundJob).one()
    initial_job.status = "succeeded"
    workflow.current_stage = "Develop"
    task.state = "failed"
    task.retry_count = 2
    task.budget = {"max_retries": 2}
    task.execution_plan = {"recommended_action": "proceed"}
    task.patch_metadata = {"patch_sha256": "stale"}
    task.validation_results = {"overall_status": "failed"}
    db_session.commit()

    run = begin_stage(db_session, workflow=workflow, stage="Develop", attempt=1)
    fail_stage(
        db_session,
        workflow=workflow,
        run=run,
        error_detail="Coding retries exhausted",
        retryable=False,
    )

    retry(db_session, workflow)

    db_session.refresh(task)
    assert task.retry_count == 0
    assert task.patch_metadata is None
    assert task.validation_results is None
    audit = (
        db_session.query(TaskAuditEvent)
        .filter_by(task_id=task.id, event_type="coding_retry_budget_reset")
        .one()
    )
    assert audit.details["previous_retry_count"] == 2
    assert audit.details["reason"] == "explicit_manual_workflow_retry"


def test_rate_limited_stage_retry_respects_upstream_delay(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
    )
    first_job = db_session.query(BackgroundJob).one()
    first_job.status = "succeeded"
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)
    before = datetime.now(UTC)

    fail_stage(
        db_session,
        workflow=workflow,
        run=run,
        error_detail="GitHub API rate limit exceeded. Retry after 57 seconds.",
        retryable=True,
        retry_delay_seconds=57,
        consume_retry=False,
    )

    db_session.refresh(workflow)
    retry_job = db_session.query(BackgroundJob).filter(BackgroundJob.id != first_job.id).one()
    assert run.status == "failed"
    assert workflow.status == "queued"
    assert workflow.current_stage == "Discover"
    assert workflow.retry_count == 0
    assert retry_job.status == "queued"
    assert retry_job.payload["attempt"] == 2
    assert _as_utc(retry_job.run_after) >= before + timedelta(seconds=56)
    assert _as_utc(retry_job.run_after) <= datetime.now(UTC) + timedelta(seconds=58)


def test_rate_limit_retry_delay_is_bounded(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
    )
    first_job = db_session.query(BackgroundJob).one()
    first_job.status = "succeeded"
    db_session.commit()
    run = begin_stage(db_session, workflow=workflow, stage="Discover", attempt=1)

    fail_stage(
        db_session,
        workflow=workflow,
        run=run,
        error_detail="Rate limited",
        retryable=True,
        retry_delay_seconds=99_999,
        consume_retry=False,
    )

    retry_job = db_session.query(BackgroundJob).filter(BackgroundJob.id != first_job.id).one()
    assert _as_utc(retry_job.run_after) <= datetime.now(UTC) + timedelta(seconds=3601)


def test_background_job_rate_limit_defers_without_consuming_attempt(db_session) -> None:  # type: ignore[no-untyped-def]
    _job, created = enqueue_job(
        db_session,
        owner_id=None,
        job_type="scheduled_discovery",
        idempotency_key="rate-limit-test-job",
        max_attempts=3,
    )
    assert created is True
    claimed = claim_next_job(db_session, worker_id="test-worker")
    assert claimed is not None
    assert claimed.attempts == 1
    before = datetime.now(UTC)

    deferred = mark_job_rate_limited(
        db_session,
        claimed,
        error_detail="GitHub API rate limit exceeded. Retry after 57 seconds.",
        retry_after=57,
    )

    assert deferred.status == "queued"
    assert deferred.attempts == 0
    assert deferred.completed_at is None
    assert deferred.worker_id is None
    assert deferred.leased_until is None
    assert _as_utc(deferred.run_after) >= before + timedelta(seconds=56)
    assert _as_utc(deferred.run_after) <= datetime.now(UTC) + timedelta(seconds=58)


def test_background_job_rate_limit_delay_uses_safe_default_and_cap(db_session) -> None:  # type: ignore[no-untyped-def]
    job, _ = enqueue_job(
        db_session,
        owner_id=None,
        job_type="scheduled_discovery",
        idempotency_key="rate-limit-default-test-job",
    )
    claimed = claim_next_job(db_session, worker_id="test-worker")
    assert claimed is not None and claimed.id == job.id
    before = datetime.now(UTC)

    deferred = mark_job_rate_limited(
        db_session,
        claimed,
        error_detail="GitHub API rate limit exceeded.",
        retry_after=99_999,
    )

    assert _as_utc(deferred.run_after) >= before + timedelta(seconds=3599)
    assert _as_utc(deferred.run_after) <= datetime.now(UTC) + timedelta(seconds=3601)
