from datetime import UTC, datetime, timedelta

from app.job_queue import JobLeaseLostError, cancel_job, mark_job_succeeded, renew_job_lease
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


def test_terminal_job_update_is_fenced_to_the_current_worker(db_session) -> None:
    job = BackgroundJob(
        job_type="contribution_workflow",
        status="running",
        payload={},
        worker_id="worker-current",
        leased_until=datetime.now(UTC) + timedelta(minutes=5),
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    try:
        mark_job_succeeded(
            db_session,
            job,
            result={"status": "stale-worker-result"},
            worker_id="worker-stale",
        )
    except JobLeaseLostError:
        pass
    else:
        raise AssertionError("A stale worker must not complete a job it no longer owns.")

    db_session.refresh(job)
    assert job.status == "running"
    assert job.worker_id == "worker-current"

    mark_job_succeeded(
        db_session,
        job,
        result={"status": "current-worker-result"},
        worker_id="worker-current",
    )
    db_session.refresh(job)
    assert job.status == "succeeded"
    assert job.worker_id is None
    assert job.result == {"status": "current-worker-result"}


async def test_worker_cancels_execution_when_lease_heartbeat_is_lost(
    db_session, monkeypatch
) -> None:
    import asyncio
    from types import SimpleNamespace

    from app import worker
    from app.job_queue import enqueue_job

    job, _ = enqueue_job(
        db_session,
        owner_id=None,
        job_type="contribution_workflow",
        payload={"workflow_id": "workflow"},
    )
    cancelled = asyncio.Event()

    async def lost_heartbeat(*args, **kwargs):
        await asyncio.sleep(0)
        db_session.query(BackgroundJob).filter_by(id=kwargs["job_id"]).update(
            {
                "worker_id": "worker-b",
                "leased_until": datetime.now(UTC) + timedelta(minutes=5),
            }
        )
        db_session.commit()
        return False

    async def long_execution(*args, **kwargs):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(worker, "_job_lease_heartbeat", lost_heartbeat)
    monkeypatch.setattr(worker, "execute_claimed_job", long_execution)

    try:
        await worker.run_worker_once(
            session=db_session,
            settings=SimpleNamespace(database_url="postgresql://example/db"),
            worker_id="worker-a",
        )
    except JobLeaseLostError:
        pass
    else:
        raise AssertionError("A worker that loses its lease must stop executing.")

    assert cancelled.is_set()
    db_session.refresh(job)
    assert job.status == "running"
    assert job.worker_id == "worker-b"


async def test_worker_requeues_owned_job_after_heartbeat_failure(db_session, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from app import worker
    from app.job_queue import enqueue_job

    job, _ = enqueue_job(
        db_session,
        owner_id=None,
        job_type="contribution_workflow",
        payload={"workflow_id": "workflow"},
    )
    cancelled = asyncio.Event()

    async def lost_heartbeat(*args, **kwargs):
        await asyncio.sleep(0)
        return False

    async def long_execution(*args, **kwargs):
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(worker, "_job_lease_heartbeat", lost_heartbeat)
    monkeypatch.setattr(worker, "execute_claimed_job", long_execution)

    result = await worker.run_worker_once(
        session=db_session,
        settings=SimpleNamespace(database_url="postgresql://example/db"),
        worker_id="worker-retry",
    )

    assert cancelled.is_set()
    assert result is not None
    db_session.refresh(job)
    assert job.status == "queued"
    assert job.worker_id is None
    assert job.leased_until is None
    assert job.attempts == 1


def test_fenced_success_honors_cancel_requested_by_another_session(session_factory) -> None:
    with session_factory() as worker_session:
        job = BackgroundJob(
            job_type="contribution_workflow",
            status="running",
            payload={},
            worker_id="worker-current",
            leased_until=datetime.now(UTC) + timedelta(minutes=5),
        )
        worker_session.add(job)
        worker_session.commit()
        worker_session.refresh(job)

        with session_factory() as control_session:
            cancel_job(control_session, job_id=job.id, owner_id=None)

        # The worker's ORM object is stale; the SQL transition must still honor the
        # cancellation flag written by the control-plane session.
        mark_job_succeeded(
            worker_session,
            job,
            result={"status": "finished-after-cancel"},
            worker_id="worker-current",
        )
        worker_session.refresh(job)
        assert job.status == "cancelled"


async def test_execute_claimed_job_uses_original_worker_identity_after_handler_commit(
    db_session, monkeypatch
) -> None:
    from types import SimpleNamespace

    from app import worker

    job = BackgroundJob(
        job_type="retention_cleanup",
        status="running",
        payload={},
        worker_id="worker-original",
        leased_until=datetime.now(UTC) + timedelta(minutes=5),
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    def handler(session, claimed_job):
        claimed_job.worker_id = "worker-new-owner"
        session.commit()
        return {"cleaned": 0}

    monkeypatch.setattr(worker, "_run_retention_cleanup", handler)

    try:
        await worker.execute_claimed_job(
            db_session,
            job,
            settings=SimpleNamespace(),
            github_client=None,
        )
    except JobLeaseLostError:
        pass
    else:
        raise AssertionError("A stale worker must not complete a job after ownership changes.")

    db_session.refresh(job)
    assert job.status == "running"
    assert job.worker_id == "worker-new-owner"
