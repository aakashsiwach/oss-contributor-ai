import pytest
from sqlalchemy.orm import Session

from app.models import ContributionTask
from app.task_lifecycle import InvalidStateTransitionError, transition_task_state


def test_stale_worker_cannot_repeat_task_state_transition(db_session) -> None:
    task = ContributionTask(
        repository_full_name="example/project",
        issue_number=17,
        github_url="https://github.com/example/project/issues/17",
        pinned_commit_sha="a" * 40,
        title="Fix a documented issue",
        task_description="A focused, reproducible change.",
        state="awaiting_execution",
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    stale_session = Session(bind=db_session.get_bind())
    try:
        stale_task = stale_session.get(ContributionTask, task.id)
        assert stale_task is not None
        assert stale_task.state == "awaiting_execution"

        transition_task_state(db_session, task, "executing")
        db_session.commit()

        with pytest.raises(InvalidStateTransitionError):
            transition_task_state(stale_session, stale_task, "executing")

        assert stale_task.state == "executing"
    finally:
        stale_session.close()
