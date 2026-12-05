"""Explicit Stage 4+ task lifecycle state machine and append-only audit logging."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import TASK_STATES, ContributionTask, TaskAuditEvent

ACTIVE_STATES = frozenset(
    {
        "qualifying",
        "context_building",
        "analyzing",
        "planning",
        "awaiting_execution",
        "executing",
        "validating",
        "awaiting_review",
    }
)
TERMINAL_STATES = frozenset({"completed", "rejected", "cancelled", "expired"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "created": frozenset(
        {"qualifying", "context_building", "planning", "rejected", "cancelled", "failed", "expired"}
    ),
    "qualifying": frozenset(
        {"context_building", "analyzing", "planning", "rejected", "failed", "cancelled", "expired"}
    ),
    "context_building": frozenset({"analyzing", "planning", "failed", "cancelled", "expired"}),
    "analyzing": frozenset({"planning", "failed", "cancelled", "expired"}),
    "planning": frozenset({"awaiting_execution", "rejected", "failed", "cancelled", "expired"}),
    "awaiting_execution": frozenset({"executing", "planning", "rejected", "cancelled", "expired"}),
    "executing": frozenset({"validating", "failed", "cancelled", "expired"}),
    "validating": frozenset(
        {"awaiting_review", "revision_requested", "failed", "cancelled", "expired"}
    ),
    "awaiting_review": frozenset(
        {"approved", "rejected", "revision_requested", "cancelled", "expired"}
    ),
    "approved": frozenset({"completed", "rejected", "revision_requested", "cancelled"}),
    "revision_requested": frozenset(
        {"created", "planning", "awaiting_execution", "cancelled", "expired"}
    ),
    "failed": frozenset({"created", "planning", "awaiting_execution", "cancelled", "expired"}),
    "completed": frozenset(),
    "rejected": frozenset(),
    "cancelled": frozenset(),
    "expired": frozenset(),
}

assert set(ALLOWED_TRANSITIONS) == set(TASK_STATES)


class InvalidStateTransitionError(Exception):
    """Raised when an invalid task state transition is requested."""

    def __init__(self, from_state: str, to_state: str) -> None:
        super().__init__(f"Invalid task state transition from '{from_state}' to '{to_state}'.")
        self.from_state = from_state
        self.to_state = to_state


def actor_label(user_id: uuid.UUID | None, *, fallback: str = "system") -> str:
    return f"user:{user_id}" if user_id is not None else fallback


def record_audit_event(
    session: Session,
    *,
    task: ContributionTask,
    event_type: str,
    actor: str,
    from_state: str | None = None,
    to_state: str | None = None,
    user_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> TaskAuditEvent:
    event = TaskAuditEvent(
        task_id=task.id,
        user_id=user_id,
        event_type=event_type,
        from_state=from_state,
        to_state=to_state,
        actor=actor,
        details=details or {},
    )
    session.add(event)
    return event


def transition_task_state(
    session: Session,
    task: ContributionTask,
    target_state: str,
    *,
    event_type: str = "state_transition",
    actor: str = "system",
    user_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    error_detail: str | None = None,
) -> ContributionTask:
    if target_state not in ALLOWED_TRANSITIONS:
        raise InvalidStateTransitionError(task.state, target_state)
    allowed = ALLOWED_TRANSITIONS[task.state]
    if target_state not in allowed:
        raise InvalidStateTransitionError(task.state, target_state)

    previous_state = task.state
    now = datetime.now(UTC)
    updates: dict[str, Any] = {"state": target_state}
    if target_state in ACTIVE_STATES and task.started_at is None:
        updates["started_at"] = now
    if target_state in TERMINAL_STATES:
        updates["ended_at"] = now
    if error_detail is not None:
        updates["error_detail"] = error_detail[:2000]

    # Persist unrelated task edits first, then compare-and-set the lifecycle state.
    # This prevents two workers holding stale ORM objects from both advancing one task.
    session.flush()
    changed = session.execute(
        update(ContributionTask)
        .where(
            ContributionTask.id == task.id,
            ContributionTask.state == previous_state,
        )
        .values(**updates)
        .execution_options(synchronize_session=False)
    )
    if changed.rowcount != 1:
        session.refresh(task, attribute_names=["state"])
        raise InvalidStateTransitionError(previous_state, target_state)

    task.state = target_state
    if "started_at" in updates:
        task.started_at = now
    if "ended_at" in updates:
        task.ended_at = now
    if error_detail is not None:
        task.error_detail = error_detail[:2000]

    record_audit_event(
        session,
        task=task,
        event_type=event_type,
        from_state=previous_state,
        to_state=target_state,
        actor=actor,
        user_id=user_id,
        details=details,
    )
    return task
