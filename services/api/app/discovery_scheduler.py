"""UTC cron dispatch for autonomous public-repository discovery.

The scheduler only enqueues read-only discovery jobs. It never creates contribution
tasks or performs GitHub writes.
"""

import uuid
from datetime import UTC, datetime, timedelta

from croniter import croniter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import job_queue
from app.agent_profile_store import get_ready_agent_profile
from app.models import UserPreference


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def enqueue_due_discovery_jobs(
    session: Session,
    *,
    now: datetime | None = None,
    owner_id: uuid.UUID | None = None,
) -> list[str]:
    """Enqueue one idempotent discovery job for each due, configured user schedule."""
    current = _as_utc(now or datetime.now(UTC))
    filters = [
        UserPreference.user_id.is_not(None),
        UserPreference.schedule_enabled.is_(True),
    ]
    if owner_id is not None:
        filters.append(UserPreference.user_id == owner_id)
    preferences = list(session.scalars(select(UserPreference).where(*filters)))
    enqueued: list[str] = []

    for pref in preferences:
        if pref.user_id is None or not croniter.is_valid(pref.schedule_cron):
            continue
        profile = get_ready_agent_profile(session, user_id=pref.user_id, role="coding")
        if profile is None or "repository.read" not in profile.allowed_tools:
            continue

        try:
            scheduled_for = croniter(
                pref.schedule_cron, current + timedelta(microseconds=1)
            ).get_prev(datetime)
        except (TypeError, ValueError):
            continue
        scheduled_for = _as_utc(scheduled_for)
        if scheduled_for > current or scheduled_for < _as_utc(pref.updated_at):
            continue

        slot = scheduled_for.strftime("%Y%m%d%H%M")
        idempotency_key = f"autonomous-discovery:{pref.user_id}:{slot}"
        try:
            job, created = job_queue.enqueue_job(
                session,
                owner_id=pref.user_id,
                job_type="autonomous_discovery",
                payload={"scheduled_for": scheduled_for.isoformat(), "timezone": "UTC"},
                idempotency_key=idempotency_key,
                max_attempts=3,
            )
        except IntegrityError:
            session.rollback()
            continue
        if created:
            enqueued.append(str(job.id))

    return enqueued
