"""Stage 6 human review and patch-hash-bound approval service."""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.coding_agent import parse_and_validate_patch, validate_patch_artifacts, verify_patch_digest
from app.models import ContributionPatchArtifact, ContributionTask, TaskApproval
from app.schemas import TaskApprovalRequest, ValidationReport
from app.task_lifecycle import actor_label, transition_task_state


class ApprovalConflictError(Exception):
    """Raised when a review decision cannot proceed in the current state or patch hash."""


class ApprovalPolicyError(Exception):
    """Raised when validation/waiver requirements for human approval are not satisfied."""


def list_task_approvals(session: Session, task_id: uuid.UUID) -> list[TaskApproval]:
    statement = (
        select(TaskApproval)
        .where(TaskApproval.task_id == task_id)
        .order_by(TaskApproval.created_at.asc(), TaskApproval.id.asc())
    )
    return list(session.scalars(statement))


def get_latest_approval(session: Session, task_id: uuid.UUID) -> TaskApproval | None:
    statement = (
        select(TaskApproval)
        .where(TaskApproval.task_id == task_id)
        .order_by(TaskApproval.created_at.desc(), TaskApproval.id.desc())
        .limit(1)
    )
    return session.scalars(statement).first()


def approve_task_patch(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    payload: TaskApprovalRequest,
    actor_override: str | None = None,
) -> TaskApproval:
    if task.state != "awaiting_review":
        raise ApprovalConflictError(
            f"Task must be in 'awaiting_review' state to approve (current: '{task.state}')."
        )
    patch = task.patch_metadata or {}
    diff_text = str(patch.get("diff_text", ""))
    expected_sha = str(patch.get("patch_sha256", ""))
    artifact_rows = list(
        session.scalars(
            select(ContributionPatchArtifact)
            .where(ContributionPatchArtifact.task_id == task.id)
            .order_by(ContributionPatchArtifact.path.asc())
        )
    )
    if not diff_text and not artifact_rows:
        raise ApprovalConflictError("Task has no generated patch metadata to approve.")
    allowed_paths = list(
        (task.scope_controls or {}).get("allowed_paths")
        or (task.execution_plan or {}).get("files_likely_to_change")
        or []
    )
    protected_paths = list((task.execution_plan or {}).get("files_must_not_change") or [])
    try:
        artifacts = validate_patch_artifacts(
            [
                {
                    "path": row.path,
                    "media_type": row.media_type,
                    "content_base64": row.content_base64,
                    "sha256": row.sha256,
                }
                for row in artifact_rows
            ],
            allowed_paths=allowed_paths,
            protected_paths=protected_paths,
        )
        parse_and_validate_patch(
            diff_text,
            allowed_paths=allowed_paths,
            protected_paths=protected_paths,
            artifacts=artifacts,
        )
    except Exception as exc:
        raise ApprovalConflictError(
            "Stored patch artifacts failed scope or integrity verification."
        ) from exc
    if not verify_patch_digest(diff_text, payload.patch_sha256, artifacts) or (
        payload.patch_sha256 != expected_sha
    ):
        raise ApprovalConflictError(
            "Approval patch_sha256 does not match the currently generated patch digest."
        )

    if task.validation_results is None:
        if not payload.waive_validation or not (payload.waiver_reason or "").strip():
            raise ApprovalPolicyError(
                "Run Stage 5 validation first or provide waive_validation=true with waiver_reason."
            )
    else:
        report = ValidationReport.model_validate(task.validation_results)
        if report.secret_findings or report.scope_findings:
            raise ApprovalPolicyError(
                "Secret scanner or scope-violation blocking findings cannot be waived."
            )
        if report.overall_status != "passed" and (
            not payload.waive_validation or not (payload.waiver_reason or "").strip()
        ):
            raise ApprovalPolicyError(
                "Validation did not pass; set waive_validation=true and provide a clear waiver_reason to approve."
            )

    actor = actor_override or actor_label(owner_id)
    approval = TaskApproval(
        task_id=task.id,
        user_id=owner_id,
        decision="approved",
        patch_sha256=expected_sha,
        validation_waived=payload.waive_validation,
        waiver_reason=(payload.waiver_reason or "").strip() or None,
        comment=payload.comment,
        actor=actor,
    )
    session.add(approval)
    session.flush()
    transition_task_state(
        session,
        task,
        "approved",
        event_type="approval_granted",
        actor=actor,
        user_id=owner_id,
        details={
            "approval_id": str(approval.id),
            "patch_sha256": expected_sha,
            "validation_waived": payload.waive_validation,
        },
    )
    session.commit()
    session.refresh(approval)
    return approval


def record_negative_decision(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    decision: str,
    comment: str,
) -> TaskApproval:
    if task.state not in {"awaiting_review", "approved"}:
        raise ApprovalConflictError(
            f"Review decisions require 'awaiting_review' or 'approved' state (current: '{task.state}')."
        )
    actor = actor_label(owner_id)
    patch_sha = str((task.patch_metadata or {}).get("patch_sha256", "")) or None
    approval = TaskApproval(
        task_id=task.id,
        user_id=owner_id,
        decision=decision,
        patch_sha256=patch_sha,
        validation_waived=False,
        comment=comment,
        actor=actor,
    )
    session.add(approval)
    session.flush()
    transition_task_state(
        session,
        task,
        decision,
        event_type="review_rejected" if decision == "rejected" else "revision_requested",
        actor=actor,
        user_id=owner_id,
        details={"approval_id": str(approval.id), "comment": comment[:300]},
        error_detail=comment[:2000],
    )
    session.commit()
    session.refresh(approval)
    return approval
