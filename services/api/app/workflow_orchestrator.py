"""Durable contribution workflow state, checkpoints, and queue coordination.

The worker executes one persisted stage per job. External effects must remain behind
existing policy-aware services; this module never performs GitHub writes itself.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import owned_by
from app.job_queue import enqueue_job
from app.models import (
    BackgroundJob,
    ContributionTask,
    ContributionWorkflow,
    WorkflowStageRun,
)

LIFECYCLE_STAGES = (
    "Discover",
    "Understand",
    "Qualify",
    "Plan",
    "Develop",
    "Test",
    "Submit PR",
    "Track contribution",
)
AUTONOMY_POLICIES = frozenset({"review_before_submit", "autonomous_pr_submission"})


class WorkflowConflictError(ValueError):
    """Raised when a workflow operation conflicts with its persisted state."""


def _stage_job_key(workflow_id: uuid.UUID, stage: str, attempt: int) -> str:
    slug = stage.lower().replace(" ", "-")
    return f"contribution-workflow:{workflow_id}:{slug}:{attempt}"


def get_workflow(
    session: Session,
    *,
    task_id: uuid.UUID,
    owner_id: uuid.UUID | None,
) -> ContributionWorkflow | None:
    return session.scalars(
        select(ContributionWorkflow).where(
            ContributionWorkflow.task_id == task_id,
            owned_by(ContributionWorkflow, owner_id),
        )
    ).one_or_none()


def list_stage_runs(session: Session, workflow_id: uuid.UUID) -> list[WorkflowStageRun]:
    return list(
        session.scalars(
            select(WorkflowStageRun)
            .where(WorkflowStageRun.workflow_id == workflow_id)
            .order_by(WorkflowStageRun.created_at.asc(), WorkflowStageRun.id.asc())
        )
    )


def _next_attempt(session: Session, workflow_id: uuid.UUID, stage: str) -> int:
    latest = session.scalars(
        select(WorkflowStageRun)
        .where(
            WorkflowStageRun.workflow_id == workflow_id,
            WorkflowStageRun.stage_name == stage,
        )
        .order_by(WorkflowStageRun.attempt.desc())
        .limit(1)
    ).first()
    return (latest.attempt + 1) if latest else 1


def enqueue_current_stage(
    session: Session,
    workflow: ContributionWorkflow,
    *,
    run_after: datetime | None = None,
) -> None:
    attempt = _next_attempt(session, workflow.id, workflow.current_stage)
    enqueue_job(
        session,
        owner_id=workflow.user_id,
        job_type="contribution_workflow",
        payload={
            "workflow_id": str(workflow.id),
            "stage": workflow.current_stage,
            "attempt": attempt,
        },
        idempotency_key=_stage_job_key(workflow.id, workflow.current_stage, attempt),
        max_attempts=workflow.max_retries + 1,
        run_after=run_after,
    )


def start_workflow(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    autonomy_policy: str,
) -> tuple[ContributionWorkflow, bool]:
    if autonomy_policy not in AUTONOMY_POLICIES:
        raise WorkflowConflictError("Unsupported contribution submission policy.")
    existing = get_workflow(session, task_id=task.id, owner_id=owner_id)
    if existing is not None:
        return existing, False
    if task.state != "created":
        raise WorkflowConflictError(
            f"Workflow can only start from a newly created task (current: '{task.state}')."
        )

    workflow = ContributionWorkflow(
        task_id=task.id,
        user_id=owner_id,
        status="queued",
        current_stage=LIFECYCLE_STAGES[0],
        autonomy_policy=autonomy_policy,
        correlation_id=uuid.uuid4().hex,
    )
    session.add(workflow)
    session.flush()
    enqueue_current_stage(session, workflow)
    session.refresh(workflow)
    return workflow, True


def begin_stage(
    session: Session,
    *,
    workflow: ContributionWorkflow,
    stage: str,
    attempt: int,
    input_data: dict[str, Any] | None = None,
) -> WorkflowStageRun:
    if workflow.status in {"paused", "cancelled", "completed", "failed"}:
        raise WorkflowConflictError(f"Workflow is not runnable (status: '{workflow.status}').")
    if stage != workflow.current_stage:
        raise WorkflowConflictError("Queued stage does not match the workflow checkpoint.")
    if stage not in LIFECYCLE_STAGES:
        raise WorkflowConflictError("Unknown contribution lifecycle stage.")

    key = _stage_job_key(workflow.id, stage, attempt)
    existing = session.scalars(
        select(WorkflowStageRun).where(WorkflowStageRun.idempotency_key == key)
    ).one_or_none()
    if existing is not None:
        if existing.status == "succeeded":
            return existing
        if existing.status == "running":
            # The queue lease may have expired after a worker crash. The stage runner
            # reconciles persisted task/PR outputs before repeating any external effect.
            workflow.status = "running"
            existing.started_at = datetime.now(UTC)
            session.commit()
            session.refresh(existing)
            return existing
        if existing.status in {"failed", "cancelled"}:
            raise WorkflowConflictError(
                "A failed stage attempt cannot be replayed; enqueue a new attempt."
            )

    now = datetime.now(UTC)
    run = WorkflowStageRun(
        workflow_id=workflow.id,
        stage_name=stage,
        attempt=attempt,
        status="running",
        idempotency_key=key,
        input_data=input_data or {},
        started_at=now,
    )
    workflow.status = "running"
    workflow.started_at = workflow.started_at or now
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def complete_stage(
    session: Session,
    *,
    workflow: ContributionWorkflow,
    run: WorkflowStageRun,
    output_data: dict[str, Any],
    evidence: dict[str, Any] | None = None,
) -> None:
    if run.status != "running" or run.stage_name != workflow.current_stage:
        raise WorkflowConflictError(
            "Stage completion does not match the active workflow checkpoint."
        )
    run.status = "succeeded"
    run.output_data = output_data
    run.evidence = evidence or {}
    run.ended_at = datetime.now(UTC)
    next_index = LIFECYCLE_STAGES.index(run.stage_name) + 1
    if workflow.cancel_requested:
        workflow.status = "cancelled"
        workflow.ended_at = datetime.now(UTC)
    elif next_index == len(LIFECYCLE_STAGES):
        workflow.status = "completed"
        workflow.ended_at = datetime.now(UTC)
    else:
        workflow.current_stage = LIFECYCLE_STAGES[next_index]
        if workflow.pause_requested:
            workflow.status = "paused"
        else:
            workflow.status = "queued"
            session.flush()
            enqueue_current_stage(session, workflow)
    session.commit()


def pause_workflow(
    session: Session,
    workflow: ContributionWorkflow,
) -> ContributionWorkflow:
    if workflow.status not in {"queued", "running"}:
        raise WorkflowConflictError(f"Workflow cannot be paused from '{workflow.status}'.")
    workflow.pause_requested = True
    active_run = session.scalars(
        select(WorkflowStageRun).where(
            WorkflowStageRun.workflow_id == workflow.id,
            WorkflowStageRun.status == "running",
        )
    ).first()
    if active_run is None:
        # Cancel the queued dispatch and persist a cancelled attempt so resume gets
        # a fresh idempotency key instead of replaying a terminal queue job.
        queued_jobs = list(
            session.scalars(
                select(BackgroundJob).where(
                    BackgroundJob.job_type == "contribution_workflow",
                    BackgroundJob.status.in_(["queued", "running"]),
                    BackgroundJob.payload["workflow_id"].as_string() == str(workflow.id),
                )
            )
        )
        now = datetime.now(UTC)
        for job in queued_jobs:
            if job.status == "queued":
                job.status = "cancelled"
                job.completed_at = now
            else:
                job.cancel_requested = True
        attempt = _next_attempt(session, workflow.id, workflow.current_stage)
        session.add(
            WorkflowStageRun(
                workflow_id=workflow.id,
                stage_name=workflow.current_stage,
                attempt=attempt,
                status="cancelled",
                idempotency_key=_stage_job_key(workflow.id, workflow.current_stage, attempt),
                error_detail="Paused before the stage worker began execution.",
                ended_at=now,
            )
        )
        workflow.status = "paused"
    else:
        # The in-flight stage is allowed to finish; complete_stage pauses at its
        # next durable checkpoint.
        workflow.status = "paused"
    session.commit()
    session.refresh(workflow)
    return workflow


def resume_workflow(
    session: Session,
    workflow: ContributionWorkflow,
) -> ContributionWorkflow:
    if workflow.status != "paused":
        raise WorkflowConflictError(f"Workflow cannot resume from '{workflow.status}'.")
    workflow.pause_requested = False
    workflow.cancel_requested = False
    workflow.status = "queued"
    enqueue_current_stage(session, workflow)
    session.commit()
    session.refresh(workflow)
    return workflow


def retry_workflow(
    session: Session,
    workflow: ContributionWorkflow,
) -> ContributionWorkflow:
    if workflow.status != "failed":
        raise WorkflowConflictError(f"Workflow cannot be retried from '{workflow.status}'.")
    workflow.status = "queued"
    workflow.retry_count = 0
    workflow.last_error = None
    workflow.ended_at = None
    workflow.cancel_requested = False
    workflow.pause_requested = False
    session.flush()
    enqueue_current_stage(session, workflow)
    session.commit()
    session.refresh(workflow)
    return workflow


def retry_failed_stage(
    session: Session,
    workflow: ContributionWorkflow,
) -> ContributionWorkflow:
    """Requeue only the failed checkpoint, preserving completed earlier stages."""
    if workflow.status != "failed":
        raise WorkflowConflictError(
            f"Workflow stage can only be retried from 'failed' (current: '{workflow.status}')."
        )
    latest = session.scalars(
        select(WorkflowStageRun)
        .where(
            WorkflowStageRun.workflow_id == workflow.id,
            WorkflowStageRun.stage_name == workflow.current_stage,
        )
        .order_by(WorkflowStageRun.attempt.desc())
        .limit(1)
    ).first()
    if latest is None or latest.status != "failed":
        raise WorkflowConflictError(
            "The current workflow checkpoint has no failed stage attempt to retry."
        )
    workflow.status = "queued"
    workflow.retry_count = 0
    workflow.last_error = None
    workflow.ended_at = None
    workflow.cancel_requested = False
    workflow.pause_requested = False
    session.flush()
    enqueue_current_stage(session, workflow)
    session.commit()
    session.refresh(workflow)
    return workflow


def cancel_workflow(
    session: Session,
    workflow: ContributionWorkflow,
) -> ContributionWorkflow:
    if workflow.status in {"completed", "failed", "cancelled"}:
        raise WorkflowConflictError(f"Workflow is already terminal ('{workflow.status}').")
    workflow.cancel_requested = True
    now = datetime.now(UTC)
    queued_jobs = list(
        session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.job_type == "contribution_workflow",
                BackgroundJob.status.in_(["queued", "running"]),
                BackgroundJob.payload["workflow_id"].as_string() == str(workflow.id),
            )
        )
    )
    for job in queued_jobs:
        if job.status == "queued":
            job.status = "cancelled"
            job.completed_at = now
        else:
            job.cancel_requested = True
    active_run = session.scalars(
        select(WorkflowStageRun).where(
            WorkflowStageRun.workflow_id == workflow.id,
            WorkflowStageRun.status == "running",
        )
    ).first()
    if active_run is None:
        queued_runs = list(
            session.scalars(
                select(WorkflowStageRun).where(
                    WorkflowStageRun.workflow_id == workflow.id,
                    WorkflowStageRun.status == "queued",
                )
            )
        )
        for queued_run in queued_runs:
            queued_run.status = "cancelled"
            queued_run.ended_at = now
            queued_run.error_detail = "Workflow was cancelled before this stage started."
        workflow.status = "cancelled"
        workflow.ended_at = now
    else:
        # Cancellation is cooperative while a stage is executing. The stage runner
        # finalizes the cancellation at the next safe checkpoint.
        workflow.status = "running"
    session.commit()
    session.refresh(workflow)
    return workflow


def fail_stage(
    session: Session,
    *,
    workflow: ContributionWorkflow,
    run: WorkflowStageRun,
    error_detail: str,
    retryable: bool,
    retry_delay_seconds: int | None = None,
    consume_retry: bool = True,
) -> None:
    run.error_detail = error_detail[:2000]
    run.ended_at = datetime.now(UTC)
    if workflow.cancel_requested:
        run.status = "cancelled"
        workflow.status = "cancelled"
        workflow.ended_at = datetime.now(UTC)
        session.commit()
        return
    run.status = "failed"
    workflow.last_error = error_detail[:2000]
    if retryable and (not consume_retry or workflow.retry_count < workflow.max_retries):
        if consume_retry:
            workflow.retry_count += 1
        workflow.status = "queued"
        delay = min(max(retry_delay_seconds or 15, 1), 3600)
        enqueue_current_stage(
            session,
            workflow,
            run_after=datetime.now(UTC) + timedelta(seconds=delay),
        )
    else:
        workflow.status = "failed"
        workflow.ended_at = datetime.now(UTC)
    session.commit()
