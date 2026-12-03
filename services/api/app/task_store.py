"""Data access and lifecycle persistence for Stage 4 contribution tasks."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app import preferences_store
from app.auth import owned_by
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


class DuplicateTaskError(Exception):
    """Raised when an active task already targets the same repository and issue."""

    def __init__(self, existing: ContributionTask) -> None:
        super().__init__(
            f"An active task already exists for {existing.repository_full_name}#{existing.issue_number}."
        )
        self.existing = existing


class DailyQuotaExceededError(Exception):
    """Raised when the user's configured daily task limit is reached."""


class TaskActiveDeleteError(Exception):
    """Raised when attempting to delete a currently active running task."""


def create_task(
    session: Session,
    payload: TaskCreate,
    *,
    owner_id: uuid.UUID | None = None,
) -> ContributionTask:
    context = get_repo_context(session, payload.context_id, owner_id=owner_id)
    if context is None:
        raise MissingContextError(f"Repository context {payload.context_id} was not found.")

    # An inspected context is repository-scoped, while a saved issue opportunity
    # carries the issue URL needed by the contribution workflow. Resolve and validate
    # the owner-scoped opportunity before choosing the task target so the UI can pass
    # only its existing opportunity_id instead of duplicating the GitHub URL.
    opportunity_id = payload.opportunity_id or context.opportunity_id
    opportunity = None
    if opportunity_id is not None:
        opportunity = session.scalars(
            select(SavedOpportunity).where(
                SavedOpportunity.id == opportunity_id,
                owned_by(SavedOpportunity, owner_id),
            )
        ).one_or_none()
        if opportunity is None:
            raise MissingOpportunityError(f"Saved opportunity {opportunity_id} was not found.")
        if opportunity.repository_full_name != context.repository_full_name:
            raise ValueError(
                "Task opportunity repository must match inspected context repository."
            )

    target_url = payload.github_url or (
        opportunity.github_url
        if opportunity is not None and opportunity.opportunity_type == "issue"
        else context.github_url
    )
    issue_number: int | None = None
    parsed = parse_opportunity_url(
        "issue" if "/issues/" in target_url else "repository",
        target_url,
    )
    if parsed.repository_full_name != context.repository_full_name:
        raise ValueError("Task github_url repository must match inspected context repository.")
    issue_number = parsed.issue_number

    pref = preferences_store.get_or_create_preferences(session, owner_id=owner_id)
    if context.repository_full_name.lower() in {r.lower() for r in pref.excluded_repositories}:
        raise ValueError(
            f"Repository '{context.repository_full_name}' is listed in your excluded repositories."
        )

    if issue_number is not None:
        # Serialize task creation for the same owner/issue across PostgreSQL workers.
        # The lock is transaction-scoped and the duplicate check below runs after it.
        if session.get_bind().dialect.name == "postgresql":
            lock_key = f"{owner_id}:{context.repository_full_name.casefold()}:{issue_number}"
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
                {"lock_key": lock_key},
            )
        existing_active = session.scalars(
            select(ContributionTask).where(
                owned_by(ContributionTask, owner_id),
                ContributionTask.repository_full_name == context.repository_full_name,
                ContributionTask.issue_number == issue_number,
                ContributionTask.state.notin_(list(TERMINAL_STATES)),
            )
        ).first()
        if existing_active is not None:
            raise DuplicateTaskError(existing_active)

    day_start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    today_count = session.scalar(
        select(func.count())
        .select_from(ContributionTask)
        .where(
            owned_by(ContributionTask, owner_id),
            ContributionTask.created_at >= day_start,
        )
    )
    if int(today_count or 0) >= pref.daily_task_limit:
        raise DailyQuotaExceededError(
            f"Daily task limit reached ({pref.daily_task_limit} task(s)/day). Adjust preferences or try tomorrow."
        )

    allowed_paths = sanitize_repo_paths(payload.allowed_paths)
    budget = payload.budget or ExecutionBudget(
        max_tokens=pref.default_max_tokens,
        max_wall_seconds=pref.default_max_wall_seconds,
    )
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
    filters = [owned_by(ContributionTask, owner_id)]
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
        owned_by(ContributionTask, owner_id),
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


def delete_task(
    session: Session,
    task_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> bool:
    task = get_task(session, task_id, owner_id=owner_id)
    if task is None:
        return False
    if task.state in {"executing", "validating", "planning"}:
        raise TaskActiveDeleteError(
            f"Cannot delete task while in active state '{task.state}'; cancel it first."
        )
    session.delete(task)
    session.commit()
    return True
