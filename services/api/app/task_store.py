"""Data access and lifecycle persistence for Stage 4 contribution tasks."""

import uuid

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.context_store import MissingOpportunityError, get_repo_context
from app.models import ContributionTask, SavedOpportunity, TaskAuditEvent
from app.schemas import ExecutionBudget, TaskCreate, TaskScopeControls, parse_opportunity_url
from app.task_lifecycle import (
    TERMINAL_STATES,
    InvalidStateTransitionError,
    actor_label,
    record_audit_event,
    transition_task_state,
)
from app.task_planner import sanitize_repo_paths


class MissingContextError(Exception):
    """Raised when a referenced repository context does not exist for this owner."""


def _task_owned_by(owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    if owner_id is None:
        return ContributionTask.user_id.is_(None)
    return ContributionTask.user_id == owner_id


def create_task(
    session: Session,
    payload: TaskCreate,
    *,
    owner_id: uuid.UUID | None = None,
) -> ContributionTask:
    context = get_repo_context(session, payload.context_id, owner_id=owner_id)
    if context is None:
        raise MissingContextError(f"Repository context {payload.context_id} was not found.")

    target_url = payload.github_url or context.github_url
    issue_number: int | None = None
    parsed = parse_opportunity_url(
        "issue" if "/issues/" in target_url else "repository",
        target_url,
    )
    if parsed.repository_full_name != context.repository_full_name:
        raise ValueError("Task github_url repository must match inspected context repository.")
    issue_number = parsed.issue_number

    opportunity_id = payload.opportunity_id or context.opportunity_id
    if opportunity_id is not None:
        opp = session.scalars(
            select(SavedOpportunity).where(
                SavedOpportunity.id == opportunity_id,
                (SavedOpportunity.user_id.is_(None))
                if owner_id is None
                else (SavedOpportunity.user_id == owner_id),
            )
        ).one_or_none()
        if opp is None:
            raise MissingOpportunityError(f"Saved opportunity {opportunity_id} was not found.")

    allowed_paths = sanitize_repo_paths(payload.allowed_paths)
    budget = payload.budget or ExecutionBudget()
    scope = TaskScopeControls(
        single_issue_only=True,
        pinned_commit_sha=context.commit_sha,
        allowed_paths=allowed_paths,
    )

    task = ContributionTask(
        user_id=owner_id,
        opportunity_id=opportunity_id,
        context_id=context.id,
        repository_full_name=context.repository_full_name,
        issue_number=issue_number,
        github_url=parsed.canonical_url,
        pinned_commit_sha=context.commit_sha,
        title=payload.title,
        task_description=payload.task_description,
        state="created",
        scope_controls=scope.model_dump(mode="json"),
        budget=budget.model_dump(mode="json"),
    )
    session.add(task)
    session.flush()
    record_audit_event(
        session,
        task=task,
        event_type="task_created",
        from_state=None,
        to_state="created",
        actor=actor_label(owner_id),
        user_id=owner_id,
        details={
            "repository": context.repository_full_name,
            "pinned_commit_sha": context.commit_sha,
            "allowed_paths": allowed_paths,
        },
    )
    session.commit()
    session.refresh(task)
    return task


def list_tasks(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
    state: str | None = None,
    repository_full_name: str | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[int, list[ContributionTask]]:
    filters = [_task_owned_by(owner_id)]
    if state is not None:
        filters.append(ContributionTask.state == state)
    if repository_full_name is not None:
        filters.append(ContributionTask.repository_full_name == repository_full_name)

    total = session.scalar(select(func.count()).select_from(ContributionTask).where(*filters))
    statement = (
        select(ContributionTask)
        .where(*filters)
        .order_by(ContributionTask.created_at.desc(), ContributionTask.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    return int(total or 0), list(session.scalars(statement))


def get_task(
    session: Session,
    task_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> ContributionTask | None:
    statement = select(ContributionTask).where(
        ContributionTask.id == task_id,
        _task_owned_by(owner_id),
    )
    return session.scalars(statement).one_or_none()


def list_task_audit_events(
    session: Session,
    task_id: uuid.UUID,
) -> list[TaskAuditEvent]:
    statement = (
        select(TaskAuditEvent)
        .where(TaskAuditEvent.task_id == task_id)
        .order_by(TaskAuditEvent.created_at.asc(), TaskAuditEvent.id.asc())
    )
    return list(session.scalars(statement))


def cancel_task(
    session: Session,
    task_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> ContributionTask | None:
    task = get_task(session, task_id, owner_id=owner_id)
    if task is None:
        return None
    if task.state in TERMINAL_STATES:
        raise InvalidStateTransitionError(task.state, "cancelled")
    transition_task_state(
        session,
        task,
        "cancelled",
        event_type="task_cancelled",
        actor=actor_label(owner_id),
        user_id=owner_id,
    )
    session.commit()
    session.refresh(task)
    return task
