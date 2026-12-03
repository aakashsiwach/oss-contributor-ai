"""Tests for leased, single-task GitHub submission claims."""

from datetime import UTC, datetime, timedelta

import pytest

from app.github_pr_service import (
    SubmissionInProgressError,
    _claim_submission_attempt,
    _mark_submission_attempt_failed,
)
from app.models import ContributionSubmissionAttempt, ContributionTask


def _approved_task(session) -> ContributionTask:  # type: ignore[no-untyped-def]
    task = ContributionTask(
        repository_full_name="example/project",
        issue_number=29,
        github_url="https://github.com/example/project/issues/29",
        pinned_commit_sha="b" * 40,
        title="Fix a reproducible issue",
        task_description="Small focused fix.",
        state="approved",
        patch_metadata={
            "diff_text": "diff --git a/example.py b/example.py\n",
            "patch_sha256": "c" * 64,
        },
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def test_submission_claim_prevents_concurrent_task_writes(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _approved_task(db_session)
    first = _claim_submission_attempt(
        db_session,
        task=task,
        owner_id=None,
        patch_sha256="c" * 64,
        requested_branch="oss-ai/task-123",
    )

    assert first.status == "in_progress"
    assert first.attempt_count == 1
    assert first.lease_until is not None

    with pytest.raises(SubmissionInProgressError):
        _claim_submission_attempt(
            db_session,
            task=task,
            owner_id=None,
            patch_sha256="c" * 64,
            requested_branch="oss-ai/task-123",
        )


def test_expired_submission_claim_can_be_reclaimed(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _approved_task(db_session)
    first = _claim_submission_attempt(
        db_session,
        task=task,
        owner_id=None,
        patch_sha256="c" * 64,
        requested_branch="oss-ai/task-123",
    )
    first.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    second = _claim_submission_attempt(
        db_session,
        task=task,
        owner_id=None,
        patch_sha256="c" * 64,
        requested_branch="oss-ai/task-123",
    )

    assert second.id == first.id
    assert second.attempt_count == 2
    assert second.status == "in_progress"


def test_failed_submission_releases_claim_for_retry(db_session) -> None:  # type: ignore[no-untyped-def]
    task = _approved_task(db_session)
    attempt = _claim_submission_attempt(
        db_session,
        task=task,
        owner_id=None,
        patch_sha256="c" * 64,
        requested_branch="oss-ai/task-123",
    )

    _mark_submission_attempt_failed(
        db_session,
        task_id=task.id,
        error=RuntimeError("GitHub returned a temporary error"),
    )

    db_session.refresh(attempt)
    assert attempt.status == "failed"
    assert attempt.lease_until is None
    assert "temporary error" in (attempt.last_error or "")

    retry = _claim_submission_attempt(
        db_session,
        task=task,
        owner_id=None,
        patch_sha256="c" * 64,
        requested_branch="oss-ai/task-123",
    )
    assert retry.attempt_count == 2
    assert retry.status == "in_progress"
