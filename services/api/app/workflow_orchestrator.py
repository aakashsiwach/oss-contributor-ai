"""Durable contribution workflow state, checkpoints, and queue coordination.

The worker executes one persisted stage per job. External effects must remain behind
existing policy-aware services; this module never performs GitHub writes itself.
"""

import hashlib
import logging
import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import owned_by
from app.handoff_contracts import StageHandoff, build_stage_completion, build_stage_handoff
from app.job_queue import enqueue_job
from app.models import (
    BackgroundJob,
    ContributionPatchArtifact,
    ContributionTask,
    ContributionWorkflow,
    RepoContext,
    WorkflowStageRun,
)
from app.task_lifecycle import record_audit_event, transition_task_state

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
ACTIVE_WORKFLOW_STATUSES = ("queued", "running")
ACTIVE_JOB_STATUSES = ("queued", "running")
STAGE_RETRY_BASE_SECONDS = 15
STAGE_RETRY_MAX_SECONDS = 300

logger = logging.getLogger(__name__)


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
    attempt = (latest.attempt + 1) if latest else 1
    # A dispatched job can die (dead letter, cancelled) before it ever records a stage
    # run. Skip attempt numbers whose idempotency key is already taken; otherwise the
    # idempotent enqueue would silently return that dead job and the workflow would stall.
    while session.scalars(
        select(BackgroundJob.id).where(
            BackgroundJob.idempotency_key == _stage_job_key(workflow_id, stage, attempt)
        )
    ).first():
        attempt += 1
    return attempt


def _retry_delay_seconds(retry_count: int) -> int:
    base_delay = min(
        STAGE_RETRY_MAX_SECONDS, STAGE_RETRY_BASE_SECONDS * (2 ** max(retry_count - 1, 0))
    )
    return max(1, int(base_delay * random.uniform(0.8, 1.2)))


def _active_run(session: Session, workflow_id: uuid.UUID) -> WorkflowStageRun | None:
    return session.scalars(
        select(WorkflowStageRun).where(
            WorkflowStageRun.workflow_id == workflow_id,
            WorkflowStageRun.status == "running",
        )
    ).first()


def _reload(session: Session, workflow: ContributionWorkflow) -> None:
    """Re-read control flags written by API requests (pause/cancel) in other sessions.

    Sessions use ``expire_on_commit=False``, so without this the worker would decide
    the next checkpoint from stale flags and overwrite a concurrent pause or cancel.
    """
    session.refresh(workflow, with_for_update=True)


def enqueue_current_stage(
    session: Session,
    workflow: ContributionWorkflow,
    *,
    run_after: datetime | None = None,
    handoff_id: str | None = None,
) -> None:
    attempt = _next_attempt(session, workflow.id, workflow.current_stage)
    task = session.get(ContributionTask, workflow.task_id)
    if task is None:
        raise WorkflowConflictError("Contribution task was not found for the workflow handoff.")
    context = session.get(RepoContext, task.context_id) if task.context_id else None
    # The stage key is deterministic, so replaying a queue job preserves the same
    # handoff identity. Each subsequent stage/attempt gets its own stable identifier.
    stable_handoff_id = (
        handoff_id or uuid.uuid5(workflow.id, f"{workflow.current_stage}:{attempt}").hex
    )
    handoff = build_stage_handoff(
        task,
        workflow,
        stage=workflow.current_stage,
        handoff_id=stable_handoff_id,
        context=context,
        attempt=attempt,
    )
    enqueue_job(
        session,
        owner_id=workflow.user_id,
        job_type="contribution_workflow",
        payload={
            "workflow_id": str(workflow.id),
            # Lets the dashboard link a job row to its contribution task.
            "task_id": str(workflow.task_id),
            "stage": workflow.current_stage,
            "attempt": attempt,
            "handoff": handoff.model_dump(mode="json"),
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
    handoff_id: str | None = None,
) -> tuple[ContributionWorkflow, bool]:
    if autonomy_policy not in AUTONOMY_POLICIES:
        raise WorkflowConflictError("Unsupported contribution submission policy.")
    if handoff_id is not None and (
        not isinstance(handoff_id, str)
        or not 8 <= len(handoff_id) <= 128
        or any(not (char.isalnum() or char in "._:-") for char in handoff_id)
    ):
        raise WorkflowConflictError("handoff_id must be 8–128 safe identifier characters.")
    existing = get_workflow(session, task_id=task.id, owner_id=owner_id)
    if existing is not None:
        if handoff_id is not None:
            expected_correlation = hashlib.sha256(
                f"{owner_id}:{task.id}:{handoff_id}".encode()
            ).hexdigest()
            if existing.correlation_id != expected_correlation:
                raise WorkflowConflictError(
                    "This task already has a workflow created by a different handoff idempotency key."
                )
        return existing, False
    if task.state != "created":
        raise WorkflowConflictError(
            f"Workflow can only start from a newly created task (current: '{task.state}')."
        )

    # The client key is namespaced to this authenticated owner/task. When the caller
    # omits it, the server creates one; task-level workflow uniqueness still makes
    # legacy start_pipeline calls idempotent.
    effective_handoff_id = handoff_id or uuid.uuid4().hex
    correlation_id = hashlib.sha256(
        f"{owner_id}:{task.id}:{effective_handoff_id}".encode()
    ).hexdigest()
    workflow = ContributionWorkflow(
        task_id=task.id,
        user_id=owner_id,
        status="queued",
        current_stage=LIFECYCLE_STAGES[0],
        autonomy_policy=autonomy_policy,
        correlation_id=correlation_id,
    )
    session.add(workflow)
    session.flush()
    enqueue_current_stage(session, workflow, handoff_id=effective_handoff_id)
    record_audit_event(
        session,
        task=task,
        event_type="workflow_handoff_dispatched",
        actor="contribution-orchestrator",
        user_id=owner_id,
        details={
            "workflow_id": str(workflow.id),
            "handoff_id": effective_handoff_id,
            "contract_version": "1",
            "executor": "oss_agent",
            "stage": workflow.current_stage,
        },
    )
    session.commit()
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
    # Serialize workers starting the same workflow checkpoint. PostgreSQL applies
    # SELECT FOR UPDATE here; the unique idempotency constraint remains the final guard.
    _reload(session, workflow)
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
    _reload(session, workflow)
    if run.status != "running" or run.stage_name != workflow.current_stage:
        raise WorkflowConflictError(
            "Stage completion does not match the active workflow checkpoint."
        )
    run.status = "succeeded"
    run.output_data = output_data
    stage_evidence = evidence or {}
    handoff_data = (run.input_data or {}).get("handoff")
    if isinstance(handoff_data, dict):
        handoff = StageHandoff.model_validate(handoff_data)
        if (
            handoff.task_id != workflow.task_id
            or handoff.workflow_id != workflow.id
            or handoff.stage_run_id != run.id
            or handoff.stage != run.stage_name
        ):
            raise WorkflowConflictError(
                "Stage completion does not match its persisted handoff contract."
            )
        completion_output_data = dict(output_data)
        task = session.get(ContributionTask, workflow.task_id)
        if task is not None:
            patch_metadata = task.patch_metadata if isinstance(task.patch_metadata, dict) else {}
            if not completion_output_data.get("patch_sha256"):
                completion_output_data["patch_sha256"] = patch_metadata.get("patch_sha256")
            if not completion_output_data.get("changed_files"):
                completion_output_data["changed_files"] = patch_metadata.get("changed_files", [])
            artifact_ids = list(
                session.scalars(
                    select(ContributionPatchArtifact.id)
                    .where(ContributionPatchArtifact.task_id == task.id)
                    .order_by(ContributionPatchArtifact.created_at.asc())
                    .limit(20)
                )
            )
            completion_output_data.setdefault(
                "patch_artifact_ids", [str(artifact_id) for artifact_id in artifact_ids]
            )
        completion = build_stage_completion(
            handoff,
            output_data=completion_output_data,
            evidence=stage_evidence,
        )
        stage_evidence = {
            **stage_evidence,
            "handoff_completion": completion.model_dump(mode="json"),
        }
    run.evidence = stage_evidence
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
    if _active_run(session, workflow.id) is not None:
        # The stage paused mid-flight is still executing; it advances the workflow at its
        # checkpoint. Dispatching another attempt would run the same stage twice.
        workflow.status = "running"
        session.commit()
    else:
        workflow.status = "queued"
        enqueue_current_stage(session, workflow)
        session.commit()
    session.refresh(workflow)
    return workflow


def _reset_failed_develop_budget(session: Session, workflow: ContributionWorkflow) -> None:
    """Give an explicit manual retry of a failed Develop stage a fresh coding budget.

    Automatic stage retries spend the task's coding budget; once it is exhausted every
    further Develop attempt fails immediately. A human choosing to retry is the review the
    budget asks for, so both manual retry paths reset it and record an audit event.
    """
    if workflow.current_stage != "Develop":
        return
    task = session.get(ContributionTask, workflow.task_id)
    if task is None or task.state not in {"failed", "executing"}:
        return
    previous_retry_count = task.retry_count
    task.retry_count = 0
    task.coding_attempts_started = 0
    task.patch_metadata = None
    task.validation_results = None
    task.run_id = None
    task.coding_checkpoint = None
    session.execute(
        delete(ContributionPatchArtifact).where(ContributionPatchArtifact.task_id == task.id)
    )
    task.error_detail = None
    if previous_retry_count:
        record_audit_event(
            session,
            task=task,
            event_type="coding_retry_budget_reset",
            actor="workflow-owner" if workflow.user_id else "operator",
            from_state=task.state,
            to_state=task.state,
            user_id=workflow.user_id,
            details={
                "previous_retry_count": previous_retry_count,
                "max_retries": int((task.budget or {}).get("max_retries", 2)),
                "workflow_id": str(workflow.id),
                "reason": "explicit_manual_workflow_retry",
            },
        )


def _rewind_failed_validation(session: Session, workflow: ContributionWorkflow) -> None:
    """Send a manual retry of a failed Test stage back to Develop for a new patch.

    Repeating Test alone would only re-read the recorded failure. A task still in
    ``validating`` (validation never finished) or holding a passed report keeps its patch,
    and a human-approved patch is never discarded.
    """
    if workflow.current_stage != "Test":
        return
    task = session.get(ContributionTask, workflow.task_id)
    if task is None or task.execution_plan is None:
        return
    session.refresh(task)
    if task.state not in {
        "awaiting_review",
        "revision_requested",
        "failed",
        "executing",
        "awaiting_execution",
    }:
        return
    if (
        task.state == "awaiting_review"
        and (task.validation_results or {}).get("overall_status") == "passed"
    ):
        return

    actor = "workflow-owner" if workflow.user_id else "operator"
    details = {
        "workflow_id": str(workflow.id),
        "previous_retry_count": task.retry_count,
        "reason": "explicit_manual_workflow_retry",
    }
    intermediate = {"awaiting_review": "revision_requested", "executing": "failed"}.get(task.state)
    for target in (intermediate, "awaiting_execution"):
        if target is None or task.state == target:
            continue
        transition_task_state(
            session,
            task,
            target,
            event_type="validation_retry_requested",
            actor=actor,
            user_id=workflow.user_id,
            details=details,
        )
    task.retry_count = 0
    task.coding_attempts_started = 0
    task.patch_metadata = None
    task.validation_results = None
    task.run_id = None
    task.coding_checkpoint = None
    session.execute(
        delete(ContributionPatchArtifact).where(ContributionPatchArtifact.task_id == task.id)
    )
    task.error_detail = None
    workflow.current_stage = "Develop"


def retry_workflow(
    session: Session,
    workflow: ContributionWorkflow,
) -> ContributionWorkflow:
    if workflow.status != "failed":
        raise WorkflowConflictError(f"Workflow cannot be retried from '{workflow.status}'.")
    _reset_failed_develop_budget(session, workflow)
    _rewind_failed_validation(session, workflow)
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
    """Requeue the failed checkpoint, preserving completed earlier stages.

    A failed validation is the exception: it rewinds to Develop for a new patch.
    """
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
    _reset_failed_develop_budget(session, workflow)
    _rewind_failed_validation(session, workflow)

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
    retry_stage: str | None = None,
) -> None:
    """Record a failed attempt; retry with exponential backoff while budget remains.

    ``retry_stage`` rewinds the checkpoint to an earlier stage when the failed stage
    cannot be repeated on its own (e.g. validation whose patch must be regenerated).
    """
    _reload(session, workflow)
    run.error_detail = error_detail[:2000]
    run.ended_at = datetime.now(UTC)
    if workflow.cancel_requested:
        run.status = "cancelled"
        workflow.status = "cancelled"
        workflow.ended_at = datetime.now(UTC)
        session.commit()
        return
    handoff_data = (run.input_data or {}).get("handoff")
    if isinstance(handoff_data, dict):
        handoff = StageHandoff.model_validate(handoff_data)
        if (
            handoff.task_id != workflow.task_id
            or handoff.workflow_id != workflow.id
            or handoff.stage_run_id != run.id
            or handoff.stage != run.stage_name
        ):
            raise WorkflowConflictError(
                "Stage failure does not match its persisted handoff contract."
            )
        completion = build_stage_completion(
            handoff,
            output_data={},
            evidence={},
            status="failed",
            failure_code="stage_execution_failed",
        )
        run.evidence = {
            **(run.evidence or {}),
            "handoff_completion": completion.model_dump(mode="json"),
        }
    run.status = "failed"
    workflow.last_error = error_detail[:2000]
    if retryable and (not consume_retry or workflow.retry_count < workflow.max_retries):
        if consume_retry:
            workflow.retry_count += 1
        if retry_stage is not None:
            if retry_stage not in LIFECYCLE_STAGES or LIFECYCLE_STAGES.index(
                retry_stage
            ) > LIFECYCLE_STAGES.index(run.stage_name):
                raise WorkflowConflictError("Workflows can only rewind to an earlier stage.")
            workflow.current_stage = retry_stage
        if workflow.pause_requested:
            workflow.status = "paused"
        else:
            workflow.status = "queued"
            delay = min(
                max(retry_delay_seconds or _retry_delay_seconds(workflow.retry_count), 1), 3600
            )
            session.flush()
            enqueue_current_stage(
                session,
                workflow,
                run_after=datetime.now(UTC) + timedelta(seconds=delay),
            )
    else:
        workflow.status = "failed"
        workflow.ended_at = datetime.now(UTC)
    session.commit()


def recover_stalled_workflows(
    session: Session,
    *,
    stale_after_seconds: int = 120,
    limit: int = 50,
) -> list[dict[str, str]]:
    """Supervisor: heal active workflows that no longer have a live dispatch job.

    A workflow should never be ``queued``/``running`` without a queued or running job.
    That invariant breaks when a worker dies and its job dead-letters, when a job is
    cancelled out from under a workflow, or after an operator intervention. Each stalled
    workflow is driven to a well-defined state: re-dispatched, retried (an orphaned
    attempt counts against the retry budget, so a stage that kills workers cannot loop
    forever), or finalized as paused/cancelled/failed. Human approval gates are untouched:
    paused workflows are never resumed here.
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=stale_after_seconds)
    statement = (
        select(ContributionWorkflow)
        .where(
            ContributionWorkflow.status.in_(ACTIVE_WORKFLOW_STATUSES),
            ContributionWorkflow.updated_at <= cutoff,
        )
        .order_by(ContributionWorkflow.updated_at.asc())
        .limit(limit)
    )
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        statement = statement.with_for_update(skip_locked=True)
    candidates = list(session.scalars(statement))
    if not candidates:
        session.commit()
        return []

    # A running row is live only while its worker lease is still valid. Treating
    # every status="running" row as active strands workflows forever when a worker
    # disappears before its heartbeat (or before it ever records a lease).
    live_ids = {
        str(payload.get("workflow_id"))
        for payload in session.scalars(
            select(BackgroundJob.payload).where(
                BackgroundJob.job_type == "contribution_workflow",
                or_(
                    BackgroundJob.status == "queued",
                    and_(
                        BackgroundJob.status == "running",
                        BackgroundJob.leased_until.is_not(None),
                        BackgroundJob.leased_until > datetime.now(UTC),
                    ),
                ),
            )
        )
        if isinstance(payload, dict)
    }
    session.commit()

    recovered: list[dict[str, str]] = []
    for workflow in candidates:
        if str(workflow.id) in live_ids:
            continue
        try:
            session.refresh(workflow, with_for_update=True)
            if workflow.status not in ACTIVE_WORKFLOW_STATUSES:
                session.commit()
                continue
            # Retire expired or lease-less dispatch rows before creating a
            # replacement. Otherwise claim_next_job could later reclaim the old
            # idempotency key as well and run the checkpoint twice.
            recovery_time = datetime.now(UTC)
            expired_dispatches = list(
                session.scalars(
                    select(BackgroundJob)
                    .where(
                        BackgroundJob.job_type == "contribution_workflow",
                        BackgroundJob.status == "running",
                        BackgroundJob.payload["workflow_id"].as_string() == str(workflow.id),
                        or_(
                            BackgroundJob.leased_until.is_(None),
                            BackgroundJob.leased_until <= recovery_time,
                        ),
                    )
                    .with_for_update()
                )
            )
            for dispatch in expired_dispatches:
                dispatch.status = "cancelled" if dispatch.cancel_requested else "dead_letter"
                dispatch.worker_id = None
                dispatch.leased_until = None
                dispatch.completed_at = recovery_time
                dispatch.error_detail = (
                    "Worker lease expired or was missing before the workflow reached a checkpoint."
                )

            # Re-check after locking expired rows. A heartbeat or a concurrent claim
            # may have made a dispatch live since the initial candidate scan.
            live_dispatch_id = session.scalars(
                select(BackgroundJob.id)
                .where(
                    BackgroundJob.job_type == "contribution_workflow",
                    BackgroundJob.payload["workflow_id"].as_string() == str(workflow.id),
                    or_(
                        and_(
                            BackgroundJob.status == "queued",
                            BackgroundJob.cancel_requested.is_(False),
                        ),
                        and_(
                            BackgroundJob.status == "running",
                            BackgroundJob.leased_until.is_not(None),
                            BackgroundJob.leased_until > datetime.now(UTC),
                        ),
                    ),
                )
                .with_for_update()
                .limit(1)
            ).first()
            if live_dispatch_id is not None:
                session.commit()
                continue

            orphan = _active_run(session, workflow.id)
            if orphan is not None:
                fail_stage(
                    session,
                    workflow=workflow,
                    run=orphan,
                    error_detail="Stage worker was lost before reaching a checkpoint.",
                    retryable=True,
                )
                action = workflow.status
            elif workflow.cancel_requested:
                workflow.status = "cancelled"
                workflow.ended_at = datetime.now(UTC)
                session.commit()
                action = "cancelled"
            elif workflow.pause_requested:
                workflow.status = "paused"
                session.commit()
                action = "paused"
            else:
                workflow.status = "queued"
                session.flush()
                enqueue_current_stage(session, workflow)
                action = "redispatched"
        except IntegrityError:
            # Another supervisor dispatched the same attempt concurrently.
            session.rollback()
            continue
        logger.warning(
            "Recovered stalled contribution workflow %s at stage %s (%s)",
            workflow.id,
            workflow.current_stage,
            action,
        )
        recovered.append(
            {"workflow_id": str(workflow.id), "stage": workflow.current_stage, "action": action}
        )
    return recovered
