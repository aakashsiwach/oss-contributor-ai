from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from app import worker
from app.models import BackgroundJob, ContributionTask, WorkflowStageRun
from app.workflow_orchestrator import LIFECYCLE_STAGES, complete_stage, start_workflow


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
    legacy_handoff = dict(job.payload["handoff"])
    legacy_handoff.pop("handoff_reason", None)
    legacy_handoff.pop("attempt", None)
    legacy_handoff.pop("input_artifact_ids", None)
    legacy_handoff["executor"] = "oss_agent"
    job.payload = {**job.payload, "handoff": legacy_handoff}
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
    assert run.input_data["handoff"]["executor"] == "platform_discovery"
    assert run.input_data["handoff"]["handoff_reason"] == "initial_dispatch"
    assert run.input_data["handoff"]["attempt"] == 1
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

    assert db_session.query(WorkflowStageRun).filter_by(workflow_id=workflow.id).count() == 0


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


@pytest.mark.asyncio
async def test_eight_stage_lifecycle_preserves_handoff_contract_and_completion_evidence(
    db_session, monkeypatch
):
    task = _task(db_session)
    workflow, _ = start_workflow(
        db_session,
        task=task,
        owner_id=None,
        autonomy_policy="review_before_submit",
        handoff_id="eight-stage-handoff-0001",
    )

    async def execute_stage(session, *, workflow, run, settings, http_client, redis_client=None):
        task_row = session.get(ContributionTask, workflow.task_id)
        output_data = {"stage_result": run.stage_name}
        evidence = {"validated": True}
        if run.stage_name == "Develop":
            task_row.coding_checkpoint = {"run_id": "coding-run-1", "phase": "completed"}
            task_row.patch_metadata = {
                "patch_sha256": "c" * 64,
                "changed_files": ["src/feature.py", "tests/test_feature.py"],
            }
            output_data.update(
                patch_sha256="c" * 64,
                changed_files=["src/feature.py", "tests/test_feature.py"],
            )
        elif run.stage_name == "Test":
            output_data.update(
                patch_sha256="c" * 64,
                checks=[{"command": "pytest -q", "exit_code": 0}],
            )
        elif run.stage_name == "Submit PR":
            output_data.update(
                draft_pr_url="https://github.com/example/project/pull/71",
                draft_only=True,
            )
        complete_stage(
            session,
            workflow=workflow,
            run=run,
            output_data=output_data,
            evidence=evidence,
        )
        return {"status": "succeeded", "stage": run.stage_name}

    monkeypatch.setattr(worker, "execute_workflow_stage", execute_stage)
    processed = []
    for _ in range(8):
        job = await worker.run_worker_once(
            session=db_session,
            settings=SimpleNamespace(database_url="sqlite://"),
            worker_id="eight-stage-worker",
        )
        assert job is not None
        assert job.status == "succeeded"
        processed.append(job)

    db_session.refresh(workflow)
    runs = list(db_session.query(WorkflowStageRun).filter_by(workflow_id=workflow.id).all())
    runs.sort(key=lambda run: LIFECYCLE_STAGES.index(run.stage_name))
    assert workflow.status == "completed"
    assert [run.stage_name for run in runs] == [
        "Discover",
        "Understand",
        "Qualify",
        "Plan",
        "Develop",
        "Test",
        "Submit PR",
        "Track contribution",
    ]
    assert len({run.input_data["handoff"]["handoff_id"] for run in runs}) == 8
    expected_executors = {
        "Discover": "platform_discovery",
        "Understand": "platform_context",
        "Qualify": "platform_qualification",
        "Plan": "plan_executor",
        "Develop": "oss_agent",
        "Test": "platform_validator",
        "Submit PR": "github_submission_gateway",
        "Track contribution": "platform_tracker",
    }
    for run in runs:
        handoff = run.input_data["handoff"]
        completion = run.evidence["handoff_completion"]
        assert handoff["contract_version"] == "1"
        assert handoff["task_id"] == str(task.id)
        assert handoff["workflow_id"] == str(workflow.id)
        assert handoff["stage_run_id"] == str(run.id)
        assert handoff["attempt"] == run.attempt
        assert handoff["executor"] == expected_executors[run.stage_name]
        if run.stage_name in {"Test", "Submit PR", "Track contribution"}:
            assert f"task-checkpoint:{task.id}" in handoff["input_artifact_ids"]
        assert handoff["handoff_reason"] == (
            "initial_dispatch" if run.stage_name == "Discover" else "next_stage"
        )
        assert handoff["task_contract"]["submission"]["draft_only"] is True
        assert handoff["task_contract"]["submission"]["auto_merge"] is False
        assert completion["handoff_id"] == handoff["handoff_id"]
        assert completion["stage_run_id"] == str(run.id)
        assert completion["status"] == "succeeded"
    test_completion = next(
        run.evidence["handoff_completion"] for run in runs if run.stage_name == "Test"
    )
    assert test_completion["patch_sha256"] == "c" * 64
    assert test_completion["changed_files"] == ["src/feature.py", "tests/test_feature.py"]
    assert test_completion["commands_executed"] == ["pytest -q"]
    assert test_completion["exit_codes"] == [0]
    assert len(processed) == 8
