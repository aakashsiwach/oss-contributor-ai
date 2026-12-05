"""Audit-trail actors resolve to the task owner's GitHub login, never another user's."""

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from app.models import User
from app.routes.tasks import _audit_event_responses
from app.task_lifecycle import actor_label


def _event(actor: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        task_id=uuid.uuid4(),
        event_type="task_state_changed",
        from_state="planning",
        to_state="awaiting_execution",
        actor=actor,
        details={},
        created_at=datetime(2026, 12, 5, tzinfo=UTC),
    )


def test_owner_actor_resolves_to_login_and_others_do_not(db_session) -> None:  # type: ignore[no-untyped-def]
    owner = User(github_user_id=4242, github_login="aakashsiwach", access_status="approved")
    stranger = User(github_user_id=4343, github_login="someone-else", access_status="approved")
    db_session.add_all([owner, stranger])
    db_session.commit()
    task = SimpleNamespace(user_id=owner.id)

    events = [
        _event(actor_label(owner.id)),
        _event(actor_label(stranger.id)),
        _event("contribution-orchestrator"),
    ]
    responses = _audit_event_responses(db_session, task, events)

    assert [r.actor_login for r in responses] == ["aakashsiwach", None, None]
    # The raw actor is preserved for audit purposes.
    assert responses[0].actor == f"user:{owner.id}"


def test_task_without_owner_leaves_actor_login_empty(db_session) -> None:  # type: ignore[no-untyped-def]
    responses = _audit_event_responses(
        db_session, SimpleNamespace(user_id=None), [_event("system")]
    )
    assert responses[0].actor_login is None
