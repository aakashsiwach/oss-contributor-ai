"""Opt-in UTC cron dispatch for owner-scoped CI health monitoring."""

import uuid
from datetime import UTC, datetime, timedelta

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import job_queue
from app.models import BackgroundJob, UserPreference


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def enqueue_due_ci_health_jobs(
    session: Session,
    *,
    now: datetime | None = None,
    owner_id: uuid.UUID | None = None,
) -> list[str]:
    """Enqueue one scan per opted-in owner and due five-field cron slot."""
    current = _as_utc(now or datetime.now(UTC))
    filters = [
        UserPreference.user_id.is_not(None),
        UserPreference.ci_monitor_enabled.is_(True),
    ]
    if owner_id is not None:
        filters.append(UserPreference.user_id == owner_id)
    preferences = list(session.scalars(select(UserPreference).where(*filters)))
    enqueued: list[str] = []
    for pref in preferences:
        if pref.user_id is None or not croniter.is_valid(pref.ci_monitor_cron):
            continue
        try:
            scheduled_for = croniter(
                pref.ci_monitor_cron, current + timedelta(microseconds=1)
            ).get_prev(datetime)
        except (TypeError, ValueError):
            continue
        scheduled_for = _as_utc(scheduled_for)
        if scheduled_for > current or scheduled_for < _as_utc(pref.updated_at):
            continue
        active_job = session.scalars(
            select(BackgroundJob)
            .where(
                BackgroundJob.user_id == pref.user_id,
                BackgroundJob.job_type == "ci_health_scan",
                BackgroundJob.status.in_(("queued", "running")),
            )
            .limit(1)
        ).one_or_none()
        if active_job is not None:
            continue
        slot = scheduled_for.strftime("%Y%m%d%H%M")
        key = f"ci-health-scan:{pref.user_id}:{slot}"
        try:
            job, created = job_queue.enqueue_job(
                session,
                owner_id=pref.user_id,
                job_type="ci_health_scan",
                payload={"scheduled_for": scheduled_for.isoformat(), "timezone": "UTC"},
                idempotency_key=key,
                max_attempts=3,
            )
        except IntegrityError:
            session.rollback()
            continue
        if created:
            enqueued.append(str(job.id))
    return enqueued
