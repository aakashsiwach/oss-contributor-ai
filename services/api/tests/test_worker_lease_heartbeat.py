from datetime import UTC, datetime, timedelta

from app.job_queue import renew_job_lease
from app.models import BackgroundJob


def test_lease_heartbeat_extends_only_the_current_workers_live_job(db_session) -> None:
    job = BackgroundJob(
        job_type="contribution_workflow",
        status="running",
        payload={},
        worker_id="worker-a",
        leased_until=datetime.now(UTC) + timedelta(seconds=10),
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    assert renew_job_lease(
        db_session,
        job_id=job.id,
        worker_id="worker-a",
        lease_seconds=3900,
    )
    db_session.refresh(job)
    assert job.leased_until is not None
    lease_until = (
        job.leased_until
        if job.leased_until.tzinfo is not None
        else job.leased_until.replace(tzinfo=UTC)
    )
    assert lease_until > datetime.now(UTC) + timedelta(minutes=60)

    assert not renew_job_lease(
        db_session,
        job_id=job.id,
        worker_id="worker-b",
        lease_seconds=3900,
    )



def test_claimed_job_cannot_be_claimed_again_while_lease_is_active(db_session) -> None:
    from app.job_queue import claim_next_job, enqueue_job

    job, created = enqueue_job(
        db_session,
        owner_id=None,
        job_type="scheduled_discovery",
        payload={"query": "is:issue"},
    )
    assert created is True

    first = claim_next_job(db_session, worker_id="worker-a")
    second = claim_next_job(db_session, worker_id="worker-b")

    assert first is not None
    assert first.id == job.id
    assert second is None
    db_session.refresh(job)
    assert job.worker_id == "worker-a"
    assert job.attempts == 1
