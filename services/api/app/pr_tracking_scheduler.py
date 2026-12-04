"""Periodic dispatch for tracking open contribution pull requests."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import distinct, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import job_queue
from app.models import BackgroundJob, ContributionPullRequest

DEFAULT_PR_STATUS_SYNC_INTERVAL_MINUTES = 15


def enqueue_due_pr_status_sync_jobs(
    session: Session,
    *,
    now: datetime | None = None,
    interval_minutes: int = DEFAULT_PR_STATUS_SYNC_INTERVAL_MINUTES,
) -> list[str]:
    """Queue one owner-scoped status refresh when an open PR has stale tracking data.

    The queue is deduplicated per owner and time slot, and an active sync prevents
    overlapping refreshes for the same account. GitHub reads remain in the worker.
    """
    if interval_minutes < 1:
        raise ValueError("PR status sync interval must be at least one minute.")

    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    current = current.astimezone(UTC)
    cutoff = current - timedelta(minutes=interval_minutes)
    slot_epoch = int(current.timestamp()) // (interval_minutes * 60)
    slot = datetime.fromtimestamp(slot_epoch * interval_minutes * 60, tz=UTC)

    owner_ids = list(
        session.scalars(
            select(distinct(ContributionPullRequest.user_id)).where(
                ContributionPullRequest.user_id.is_not(None),
                ContributionPullRequest.pr_state == "open",
                or_(
                    ContributionPullRequest.last_synced_at.is_(None),
                    ContributionPullRequest.last_synced_at <= cutoff,
                ),
            )
        )
    )

    enqueued: list[str] = []
    for owner_id in owner_ids:
        active_job = session.scalars(
            select(BackgroundJob.id)
            .where(
                BackgroundJob.user_id == owner_id,
                BackgroundJob.job_type == "pr_status_sync",
                BackgroundJob.status.in_(("queued", "running")),
            )
            .limit(1)
        ).first()
        if active_job is not None:
            continue

        idempotency_key = f"pr-status-sync:{owner_id}:{slot:%Y%m%d%H%M}"
        try:
            job, created = job_queue.enqueue_job(
                session,
                owner_id=owner_id,
                job_type="pr_status_sync",
                payload={
                    "scheduled_for": slot.isoformat(),
                    "interval_minutes": interval_minutes,
                },
                idempotency_key=idempotency_key,
                max_attempts=3,
            )
        except IntegrityError:
            # Concurrent scheduler ticks can race on the same owner/slot key.
            session.rollback()
            continue
        if created:
            enqueued.append(str(job.id))

    return enqueued
