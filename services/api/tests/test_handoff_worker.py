from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import worker
from app.models import BackgroundJob, ContributionTask, WorkflowStageRun
from app.workflow_orchestrator import complete_stage, start_workflow


def _task(session):
    task = ContributionTask(
        repository_full_name="example/project",
        issue_number=71,
        github_url="https://github.com/example/project/issues/71",
        pinned_commit_sha="f" * 40,
        title="Persist the stage handoff",
        task_description="Verify the durable handoff and worker lease.",
        state="created",
        scope_controls={"allowed_paths": ["src/feature.py"]},
        budget={"max_tokens": 8000, "max_wall_seconds": 180, "max_retries": 2},
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


@pytest.mark.asyncio
async def test_worker_persists_handoff_stage_run_and_writer_lease(db_session, monkeypatch):
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
        handoff_id="worker-handoff-0001",
    )
    job = db_session.query(BackgroundJob).one()
    job.status = "running"
    job.worker_id = "worker-handoff-test"
    job.leased_until = datetime.now(UTC) + timedelta(minutes=10)
    db_session.commit()

    async def execute_stage(session, *, workflow, run, settings, http_client, redis_client=None):
        complete_stage(
            session,
            workflow=workflow,
            run=run,
            output_data={"issue_state": "open"},
            evidence={"source_verified": True},
        )
        return {"status": "succeeded"}

    monkeypatch.setattr(worker, "execute_workflow_stage", execute_stage)
    result = await worker._run_contribution_workflow(
        db_session,
        job,
        settings=SimpleNamespace(),
    )

    runs = list(db_session.query(WorkflowStageRun).filter_by(workflow_id=workflow.id).all())
    assert len(runs) == 1
    run = runs[0]
    assert run.input_data["handoff"]["contract_version"] == "1"
    assert run.input_data["handoff"]["stage_run_id"] == str(run.id)
    assert run.input_data["handoff"]["handoff_id"] == "worker-handoff-0001"
    assert run.input_data["writer_lease"]["job_id"] == str(job.id)
    assert run.input_data["writer_lease"]["worker_id"] == "worker-handoff-test"
    assert run.evidence["handoff_completion"]["stage_run_id"] == str(run.id)
    assert result["handoff_id"] == "worker-handoff-0001"
    assert result["handoff_completion"]["status"] == "succeeded"


@pytest.mark.asyncio
async def test_worker_rejects_expired_writer_lease_before_starting_stage(db_session):
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
    )
    job = db_session.query(BackgroundJob).one()
    job.status = "running"
    job.worker_id = "stale-worker"
    job.leased_until = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    with pytest.raises(ValueError, match="writer lease expired"):
        await worker._run_contribution_workflow(
            db_session,
            job,
            settings=SimpleNamespace(),
        )

    assert db_session.query(worker.WorkflowStageRun).filter_by(workflow_id=workflow.id).count() == 0



@pytest.mark.asyncio
async def test_worker_rejects_task_scope_changed_after_handoff_was_enqueued(db_session):
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
        handoff_id="worker-handoff-0002",
    )
    job = db_session.query(BackgroundJob).one()
    job.status = "running"
    job.worker_id = "worker-handoff-test"
    job.leased_until = datetime.now(UTC) + timedelta(minutes=10)
    task.scope_controls = {"allowed_paths": ["src/changed-after-queue.py"]}
    db_session.commit()

    with pytest.raises(ValueError, match="current owned task contract"):
        await worker._run_contribution_workflow(
            db_session,
            job,
            settings=SimpleNamespace(),
        )

    assert db_session.query(WorkflowStageRun).filter_by(workflow_id=workflow.id).count() == 0


@pytest.mark.asyncio
async def test_worker_rejects_contribution_job_without_a_claimed_writer_lease(db_session):
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
    )
    job = db_session.query(BackgroundJob).one()
    job.status = "running"
    job.worker_id = None
    job.leased_until = None
    db_session.commit()

    with pytest.raises(ValueError, match="active queue writer lease"):
        await worker._run_contribution_workflow(
            db_session,
            job,
            settings=SimpleNamespace(),
        )

    assert db_session.query(WorkflowStageRun).filter_by(workflow_id=workflow.id).count() == 0
