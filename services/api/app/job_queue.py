"""Stage 8 PostgreSQL-backed durable job queue & cooperative cancellation (ADR-0005)."""

import random
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import owned_by
from app.models import BackgroundJob


class JobStateError(Exception):
    """Raised when cancelling or running a job in an invalid state."""


def enqueue_job(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    job_type: str,
    payload: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    max_attempts: int = 3,
    run_after: datetime | None = None,
) -> tuple[BackgroundJob, bool]:
    """Enqueue a job idempotently; returns ``(job, created)``."""
    if idempotency_key:
        existing = session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.idempotency_key == idempotency_key,
                owned_by(BackgroundJob, owner_id),
            )
        ).one_or_none()
        if existing is not None:
            return existing, False

    job = BackgroundJob(
        user_id=owner_id,
        job_type=job_type,
        idempotency_key=idempotency_key,
        status="queued",
        payload=payload or {},
        max_attempts=max_attempts,
        run_after=run_after or datetime.now(UTC),
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job, True


def list_jobs(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[int, list[BackgroundJob]]:
    filters = [owned_by(BackgroundJob, owner_id)]
    total = session.scalar(select(func.count()).select_from(BackgroundJob).where(*filters))
    statement = (
        select(BackgroundJob)
        .where(*filters)
        .order_by(BackgroundJob.created_at.desc(), BackgroundJob.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    return int(total or 0), list(session.scalars(statement))


def get_job(
    session: Session,
    job_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> BackgroundJob | None:
    return session.scalars(
        select(BackgroundJob).where(
            BackgroundJob.id == job_id,
            owned_by(BackgroundJob, owner_id),
        )
    ).one_or_none()


def claim_next_job(
    session: Session,
    *,
    worker_id: str,
    lease_seconds: int = 3_900,
    owner_id: uuid.UUID | None = None,
    filter_owner: bool = False,
) -> BackgroundJob | None:
    """Claim one eligible queued job (uses SKIP LOCKED when running on PostgreSQL)."""
    now = datetime.now(UTC)
    # Recover jobs whose worker lease expired. Stage handlers reconcile persisted
    # side effects before retrying the same idempotency key.
    expired_jobs = list(
        session.scalars(
            select(BackgroundJob)
            .where(
                BackgroundJob.status == "running",
                BackgroundJob.leased_until.is_not(None),
                BackgroundJob.leased_until <= now,
            )
            .with_for_update(skip_locked=True)
        )
    )
    for expired in expired_jobs:
        expired.worker_id = None
        expired.leased_until = None
        if expired.cancel_requested:
            expired.status = "cancelled"
            expired.completed_at = now
        elif expired.attempts >= expired.max_attempts:
            expired.status = "dead_letter"
            expired.completed_at = now
            expired.error_detail = "Worker lease expired after the maximum number of attempts."
        else:
            expired.status = "queued"
            expired.run_after = now
    if expired_jobs:
        session.flush()

    filters = [
        BackgroundJob.status == "queued",
        BackgroundJob.cancel_requested.is_(False),
        BackgroundJob.run_after <= now,
    ]
    if filter_owner:
        filters.append(owned_by(BackgroundJob, owner_id))
    stmt = (
        select(BackgroundJob)
        .where(*filters)
        .order_by(BackgroundJob.run_after.asc(), BackgroundJob.created_at.asc())
        .limit(1)
    )
    if session.bind is not None and session.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    candidate = session.scalars(stmt).first()
    if candidate is None:
        if expired_jobs:
            session.commit()
        return None

    # The row lock protects PostgreSQL workers; the conditional UPDATE is also
    # required for dialects without SELECT FOR UPDATE (including SQLite tests).
    # Only one worker can move a queued row to running and acquire its lease.
    claimed = session.execute(
        update(BackgroundJob)
        .where(
            BackgroundJob.id == candidate.id,
            BackgroundJob.status == "queued",
            BackgroundJob.cancel_requested.is_(False),
            BackgroundJob.run_after <= now,
        )
        .values(
            status="running",
            attempts=BackgroundJob.attempts + 1,
            worker_id=worker_id,
            leased_until=now + timedelta(seconds=lease_seconds),
        )
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        session.rollback()
        return None

    session.commit()
    session.expire_all()
    return session.get(BackgroundJob, candidate.id)


def renew_job_lease(
    session: Session,
    *,
    job_id: uuid.UUID,
    worker_id: str,
    lease_seconds: int = 3_900,
) -> bool:
    """Extend a live worker lease only while this worker still owns the running job."""
    result = session.execute(
        update(BackgroundJob)
        .where(
            BackgroundJob.id == job_id,
            BackgroundJob.status == "running",
            BackgroundJob.worker_id == worker_id,
            BackgroundJob.cancel_requested.is_(False),
            # An expired lease belongs to the recovery path, not the old worker.
            BackgroundJob.leased_until.is_not(None),
            BackgroundJob.leased_until > datetime.now(UTC),
        )
        .values(leased_until=datetime.now(UTC) + timedelta(seconds=lease_seconds))
        .execution_options(synchronize_session=False)
    )
    session.commit()
    return bool(result.rowcount)


def mark_job_succeeded(
    session: Session,
    job: BackgroundJob,
    *,
    result: dict[str, Any],
) -> BackgroundJob:
    job.status = "cancelled" if job.cancel_requested else "succeeded"
    job.result = result
    job.error_detail = None
    job.leased_until = None
    job.completed_at = datetime.now(UTC)
    session.commit()
    session.refresh(job)
    return job


def mark_job_failed(
    session: Session,
    job: BackgroundJob,
    *,
    error_detail: str,
) -> BackgroundJob:
    now = datetime.now(UTC)
    job.error_detail = error_detail[:2000]
    job.leased_until = None
    if job.cancel_requested:
        job.status = "cancelled"
        job.completed_at = now
    elif job.attempts >= job.max_attempts:
        job.status = "dead_letter"
        job.completed_at = now
    else:
        base_delay = min(300, 15 * (2 ** max(job.attempts - 1, 0)))
        backoff_seconds = max(1, int(base_delay * random.uniform(0.8, 1.2)))
        job.status = "queued"
        job.run_after = now + timedelta(seconds=backoff_seconds)
    session.commit()
    session.refresh(job)
    return job


def mark_job_rate_limited(
    session: Session,
    job: BackgroundJob,
    *,
    error_detail: str,
    retry_after: int | None,
) -> BackgroundJob:
    """Defer a job until GitHub's rate-limit window resets without burning an attempt."""
    now = datetime.now(UTC)
    delay = min(max(retry_after or 60, 1), 3600)
    job.status = "cancelled" if job.cancel_requested else "queued"
    job.error_detail = error_detail[:2000]
    job.leased_until = None
    job.worker_id = None
    job.completed_at = now if job.cancel_requested else None
    if not job.cancel_requested:
        # Rate limits are external capacity signals, not failed application attempts.
        job.attempts = max(0, job.attempts - 1)
        job.run_after = now + timedelta(seconds=delay)
    session.commit()
    session.refresh(job)
    return job


def cancel_job(
    session: Session,
    *,
    job_id: uuid.UUID,
    owner_id: uuid.UUID | None = None,
) -> BackgroundJob | None:
    job = get_job(session, job_id, owner_id=owner_id)
    if job is None:
        return None
    if job.status in {"succeeded", "cancelled", "dead_letter"}:
        raise JobStateError(f"Job is already terminal (status: '{job.status}').")
    job.cancel_requested = True
    if job.status == "queued":
        job.status = "cancelled"
        job.completed_at = datetime.now(UTC)
    session.commit()
    session.refresh(job)
    return job
