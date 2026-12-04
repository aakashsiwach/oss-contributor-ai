"""Periodic contribution PR tracking scheduler tests."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.job_queue import mark_job_succeeded
from app.models import (
    BackgroundJob,
    ContributionPullRequest,
    ContributionTask,
    TaskApproval,
    User,
)
from app.pr_tracking_scheduler import enqueue_due_pr_status_sync_jobs


def _open_pr(session: Session, *, user_id: uuid.UUID) -> ContributionPullRequest:
    task = ContributionTask(
        user_id=user_id,
        repository_full_name="example/project",
        issue_number=42,
        github_url="https://github.com/example/project/issues/42",
        pinned_commit_sha="a" * 40,
        title="Fix example",
        task_description="A bounded test task",
        state="completed",
    )
    session.add(task)
    session.flush()
    approval = TaskApproval(
        task_id=task.id,
        user_id=user_id,
        decision="approved",
        patch_sha256="b" * 64,
        actor="user",
        comment="approved",
    )
    session.add(approval)
    session.flush()
    pr = ContributionPullRequest(
        task_id=task.id,
        user_id=user_id,
        approval_id=approval.id,
        repository_full_name="example/project",
        fork_full_name="contributor/project",
        branch_name="oss-ai/fix-example",
        pr_number=17,
        pr_url="https://github.com/example/project/pull/17",
        title="Fix example",
        body="",
        patch_sha256="b" * 64,
        pr_state="open",
        ci_status="pending",
        maintainer_outcome="pending",
        last_synced_at=None,
    )
    session.add(pr)
    session.commit()
    return pr


def test_due_open_pull_request_queues_one_owner_scoped_sync_job(db_session: Session) -> None:
    user = User(github_user_id=90001, github_login="tracking-user", access_status="approved")
    db_session.add(user)
    db_session.commit()
    _open_pr(db_session, user_id=user.id)
    now = datetime(2026, 12, 4, 12, 7, tzinfo=UTC)

    first = enqueue_due_pr_status_sync_jobs(db_session, now=now)
    second = enqueue_due_pr_status_sync_jobs(db_session, now=now)

    assert len(first) == 1
    assert second == []
    jobs = list(
        db_session.query(BackgroundJob)
        .filter_by(user_id=user.id, job_type="pr_status_sync")
        .all()
    )
    assert len(jobs) == 1
    assert jobs[0].status == "queued"
    assert jobs[0].payload["interval_minutes"] == 15


def test_pr_status_sync_reschedules_after_previous_job_finishes(db_session: Session) -> None:
    user = User(github_user_id=90002, github_login="tracking-user-two", access_status="approved")
    db_session.add(user)
    db_session.commit()
    _open_pr(db_session, user_id=user.id)
    first_time = datetime(2026, 12, 4, 12, 7, tzinfo=UTC)

    first_ids = enqueue_due_pr_status_sync_jobs(db_session, now=first_time)
    first_job = db_session.get(BackgroundJob, uuid.UUID(first_ids[0]))
    assert first_job is not None
    mark_job_succeeded(db_session, first_job, result={"synced_count": 1})

    next_ids = enqueue_due_pr_status_sync_jobs(
        db_session,
        now=first_time + timedelta(minutes=15),
    )

    assert len(next_ids) == 1
    assert next_ids[0] != first_ids[0]


def test_pr_tracking_scheduler_rejects_non_positive_interval(db_session: Session) -> None:
    with pytest.raises(ValueError, match="at least one minute"):
        enqueue_due_pr_status_sync_jobs(db_session, interval_minutes=0)
