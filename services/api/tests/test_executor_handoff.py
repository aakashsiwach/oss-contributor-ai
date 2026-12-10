from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier

from sqlalchemy import text

import pytest

from app.executor_handoff import (
    ExecutorHandoffPatch,
    HandoffConflictError,
    HandoffPolicyError,
    claim_external_executor_handoff,
    complete_external_executor_handoff,
    create_external_executor_handoff,
    expire_stale_external_handoffs,
    fail_external_executor_handoff,
    get_external_executor_handoff,
    request_external_executor_fallback,
)
from app.mcp_server import MCPIdentity, _owned_task
from app.models import (
    ContributionTask,
    ContributionWorkflow,
    User,
    WorkflowStageRun,
)
from app.workflow_orchestrator import WorkflowConflictError, cancel_workflow, resume_workflow


def _seed_handoff(session_factory, *, task_state: str = "executing"):
    user_id = uuid.uuid4()
    task_id = uuid.uuid4()
    workflow_id = uuid.uuid4()
    run_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=9_000_000 + uuid.uuid4().int % 900_000,
            github_login=f"handoff-{uuid.uuid4().hex[:8]}",
            access_status="approved",
        )
        task = ContributionTask(
            id=task_id,
            user_id=user_id,
            repository_full_name="example/project",
            issue_number=42,
            github_url="https://github.com/example/project/issues/42",
            pinned_commit_sha="a" * 40,
            title="Add a safe helper",
            task_description="Implement the helper and add focused tests.",
            state=task_state,
            execution_plan={
                "problem_statement": "Add a helper",
                "files_likely_to_change": ["src"],
                "files_must_not_change": ["src/generated/**"],
                "acceptance_criteria": ["The helper returns the expected value."],
                "proposed_approach": ["Add the helper in src/example.py."],
                "validation_commands": ["pytest -q"],
            },
            scope_controls={
                "allowed_paths": ["src"],
                "external_executor_fallback": {
                    "enabled": True,
                    "attempts": 0,
                    "max_attempts": 2,
                },
            },
            budget={"max_retries": 2},
        )
        workflow = ContributionWorkflow(
            id=workflow_id,
            task_id=task_id,
            user_id=user_id,
            status="running",
            current_stage="Develop",
            autonomy_policy="review_before_submit",
            policy_version=1,
            correlation_id=uuid.uuid4().hex,
        )
        run = WorkflowStageRun(
            id=run_id,
            workflow_id=workflow_id,
            stage_name="Develop",
            attempt=1,
            status="running",
            idempotency_key=f"test-handoff:{uuid.uuid4().hex}",
            input_data={"task_id": str(task_id)},
            evidence={},
        )
        session.add(user)
        session.flush()
        session.add_all([task, workflow, run])
        session.commit()
        handoff = create_external_executor_handoff(session, task=task, workflow=workflow, run=run)
        return {
            "user_id": user_id,
            "task_id": task_id,
            "workflow_id": workflow_id,
            "run_id": run_id,
            "handoff_id": uuid.UUID(handoff["handoff_id"]),
            "token_one": uuid.uuid4(),
            "token_two": uuid.uuid4(),
        }


def _load(session, ids):
    task = session.get(ContributionTask, ids["task_id"])
    workflow = session.get(ContributionWorkflow, ids["workflow_id"])
    assert task is not None and workflow is not None
    return task, workflow


def test_handoff_claim_is_single_writer_and_idempotent(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        first = claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        assert first["status"] == "claimed"
        assert first["idempotent"] is False

    with session_factory() as session:
        task, workflow = _load(session, ids)
        repeated = claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        assert repeated["idempotent"] is True

    with session_factory() as session:
        task, workflow = _load(session, ids)
        with pytest.raises(HandoffConflictError, match="Another MCP executor"):
            claim_external_executor_handoff(
                session,
                task=task,
                workflow=workflow,
                token_id=ids["token_two"],
                handoff_id=ids["handoff_id"],
            )


def test_handoff_rejects_out_of_scope_patch_and_keeps_lease(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        unsafe = (
            "--- /dev/null\n+++ b/README.md\n@@ -0,0 +1 @@\n+outside the approved source scope\n"
        )
        with pytest.raises(HandoffPolicyError, match="out-of-scope"):
            complete_external_executor_handoff(
                session,
                task=task,
                workflow=workflow,
                token_id=ids["token_one"],
                payload=ExecutorHandoffPatch(handoff_id=ids["handoff_id"], patch_diff=unsafe),
            )
        assert task.state == "executing"
        assert workflow.status == "paused"


def test_handoff_rejects_secret_findings(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        secret_diff = "--- /dev/null\n+++ b/src/example.py\n@@ -0,0 +1 @@\n+token = 'ghp_abcdefghijklmnopqrstuvwxyz1234567890'\n"
        with pytest.raises(HandoffPolicyError, match="potential secret"):
            complete_external_executor_handoff(
                session,
                task=task,
                workflow=workflow,
                token_id=ids["token_one"],
                payload=ExecutorHandoffPatch(handoff_id=ids["handoff_id"], patch_diff=secret_diff),
            )


def test_handoff_completion_advances_to_isolated_test_stage(session_factory):
    ids = _seed_handoff(session_factory)
    diff = "--- /dev/null\n+++ b/src/example.py\n@@ -0,0 +1 @@\n+def answer():\n+    return 42\n"
    with session_factory() as session:
        task, workflow = _load(session, ids)
        claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        result = complete_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            payload=ExecutorHandoffPatch(handoff_id=ids["handoff_id"], patch_diff=diff),
        )
        assert result["status"] == "completed"
        assert result["next_stage"] == "Test"
        assert result["sandbox_validation_pending"] is True
        assert result["auto_merge"] is False
        assert task.state == "validating"
        assert task.patch_metadata["executor"] == "mcp_external"
        assert task.patch_metadata["patch_sha256"] == result["patch_sha256"]
        assert workflow.current_stage == "Test"
        assert workflow.status == "queued"
        assert workflow.pause_requested is False
        completed_run = session.get(WorkflowStageRun, ids["run_id"])
        assert completed_run.evidence["executor_handoff"]["state"] == "completed"
        replay = complete_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            payload=ExecutorHandoffPatch(handoff_id=ids["handoff_id"], patch_diff=diff),
        )
        assert replay["idempotent"] is True
        with pytest.raises(HandoffConflictError, match="different patch"):
            complete_external_executor_handoff(
                session,
                task=task,
                workflow=workflow,
                token_id=ids["token_one"],
                payload=ExecutorHandoffPatch(handoff_id=ids["handoff_id"], patch_diff=diff + "\n"),
            )


def test_handoff_failure_is_audited_and_can_be_retried_within_budget(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        failed = fail_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
            reason="Executor could not produce a valid patch.",
        )
        assert failed["status"] == "failed"
        assert failed["fallback_attempts_remaining"] == 1
        repeated_failure = fail_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
            reason="Executor could not produce a valid patch.",
        )
        assert repeated_failure["idempotent"] is True
        assert task.state == "failed"
        assert workflow.status == "failed"
        failed_handoff = get_external_executor_handoff(session, task=task, workflow=workflow)
        assert failed_handoff["status"] == "failed"

    with session_factory() as session:
        task, workflow = _load(session, ids)
        retried = request_external_executor_fallback(
            session,
            task=task,
            workflow=workflow,
            user_id=ids["user_id"],
            token_id=ids["token_two"],
        )
        assert retried["status"] == "queued"
        assert retried["current_stage"] == "Develop"
        assert retried["attempt"] == 2
        assert task.scope_controls["external_executor_fallback"]["enabled"] is True
        duplicate = request_external_executor_fallback(
            session,
            task=task,
            workflow=workflow,
            user_id=ids["user_id"],
            token_id=ids["token_two"],
        )
        assert duplicate["idempotent"] is True
        assert duplicate["attempt"] == 2


def test_handoff_rejects_expired_lease(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        claimed = claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        assert claimed["status"] == "claimed"
        run = session.get(WorkflowStageRun, ids["run_id"])
        handoff = dict(run.evidence["executor_handoff"])
        handoff["lease_until"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        run.evidence = {**run.evidence, "executor_handoff": handoff}
        session.commit()

    with session_factory() as session:
        task, workflow = _load(session, ids)
        with pytest.raises(HandoffConflictError, match="lease expired"):
            complete_external_executor_handoff(
                session,
                task=task,
                workflow=workflow,
                token_id=ids["token_one"],
                payload=ExecutorHandoffPatch(
                    handoff_id=ids["handoff_id"],
                    patch_diff="--- /dev/null\n+++ b/src/example.py\n@@ -0,0 +1 @@\n+value = 1\n",
                ),
            )


def test_expired_external_executor_lease_can_be_reclaimed_once_then_fails_closed(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        first = claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        assert first["status"] == "claimed"
        run = session.get(WorkflowStageRun, ids["run_id"])
        handoff = dict(run.evidence["executor_handoff"])
        handoff["lease_until"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        run.evidence = {**run.evidence, "executor_handoff": handoff}
        session.commit()

    with session_factory() as session:
        task, workflow = _load(session, ids)
        second = claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_two"],
            handoff_id=ids["handoff_id"],
        )
        assert second["status"] == "claimed"
        assert second["idempotent"] is False
        run = session.get(WorkflowStageRun, ids["run_id"])
        handoff = dict(run.evidence["executor_handoff"])
        handoff["lease_until"] = (datetime.now(UTC) - timedelta(seconds=1)).isoformat()
        run.evidence = {**run.evidence, "executor_handoff": handoff}
        session.commit()

    with session_factory() as session:
        task, workflow = _load(session, ids)
        with pytest.raises(HandoffConflictError, match="bounded claim attempts"):
            claim_external_executor_handoff(
                session,
                task=task,
                workflow=workflow,
                token_id=uuid.uuid4(),
                handoff_id=ids["handoff_id"],
            )
        assert task.state == "failed"
        assert workflow.status == "failed"


def test_resume_is_blocked_while_external_handoff_is_active(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        _, workflow = _load(session, ids)
        with pytest.raises(WorkflowConflictError, match="waiting for an external executor"):
            resume_workflow(session, workflow)


def test_cancel_terminalizes_pending_external_handoff(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        cancelled = cancel_workflow(session, workflow)
        run = session.get(WorkflowStageRun, ids["run_id"])
        assert cancelled.status == "cancelled"
        assert task.state == "cancelled"
        assert run.status == "cancelled"
        assert run.evidence["executor_handoff"]["state"] == "cancelled"


def test_supervisor_expires_unclaimed_handoff_after_deadline(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        run = session.get(WorkflowStageRun, ids["run_id"])
        handoff = dict(run.evidence["executor_handoff"])
        handoff["created_at"] = (datetime.now(UTC) - timedelta(hours=25)).isoformat()
        run.evidence = {**run.evidence, "executor_handoff": handoff}
        session.commit()

    with session_factory() as session:
        expired = expire_stale_external_handoffs(session, pending_timeout_seconds=60)
        assert expired == [
            {
                "workflow_id": str(ids["workflow_id"]),
                "stage": "Develop",
                "action": "external_handoff_expired",
            }
        ]
        task, workflow = _load(session, ids)
        run = session.get(WorkflowStageRun, ids["run_id"])
        assert workflow.status == "failed"
        assert task.state == "failed"
        assert run.status == "failed"
        assert run.evidence["executor_handoff"]["state"] == "expired"


def test_external_handoff_task_lookup_is_owner_scoped(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        identity = MCPIdentity(
            user_id=uuid.uuid4(),
            token_id=uuid.uuid4(),
            scopes=frozenset({"tasks:read", "repository:read", "executor:write"}),
        )
        with pytest.raises(ValueError, match="not found in this user's workspace"):
            _owned_task(session, identity, str(ids["task_id"]))


def test_handoff_contract_is_versioned_and_pinned(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        result = get_external_executor_handoff(session, task=task, workflow=workflow)
        contract = result["contract"]
        assert contract["contract_version"] == "1"
        assert contract["repository"] == "example/project"
        assert contract["issue_number"] == 42
        assert contract["base_commit_sha"] == "a" * 40
        assert contract["allowed_paths"] == ["src"]
        assert contract["submission_policy"] == "review_before_submit"
        assert contract["max_patch_bytes"] == 256 * 1024


def test_handoff_rejects_malformed_and_null_byte_diffs(session_factory):
    ids = _seed_handoff(session_factory)
    with session_factory() as session:
        task, workflow = _load(session, ids)
        claim_external_executor_handoff(
            session,
            task=task,
            workflow=workflow,
            token_id=ids["token_one"],
            handoff_id=ids["handoff_id"],
        )
        for patch_diff in ("not a unified diff", "\x00"):
            with pytest.raises(HandoffPolicyError):
                complete_external_executor_handoff(
                    session,
                    task=task,
                    workflow=workflow,
                    token_id=ids["token_one"],
                    payload=ExecutorHandoffPatch(
                        handoff_id=ids["handoff_id"], patch_diff=patch_diff
                    ),
                )
        assert task.state == "executing"
        assert workflow.status == "paused"


def test_postgres_concurrent_handoff_claims_have_one_writer(session_factory):
    with session_factory() as session:
        if session.get_bind().dialect.name != "postgresql":
            pytest.skip("PostgreSQL row-lock contention is verified in the PostgreSQL CI job.")
    ids = _seed_handoff(session_factory)
    barrier = Barrier(2)

    def claim(token_id):
        barrier.wait(timeout=10)
        with session_factory() as session:
            session.execute(text("SET LOCAL lock_timeout = '5s'"))
            session.execute(text("SET LOCAL statement_timeout = '20s'"))
            task, workflow = _load(session, ids)
            try:
                result = claim_external_executor_handoff(
                    session,
                    task=task,
                    workflow=workflow,
                    token_id=token_id,
                    handoff_id=ids["handoff_id"],
                )
                return result["status"]
            except HandoffConflictError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim, [ids["token_one"], ids["token_two"]]))
    assert sorted(results) == ["claimed", "conflict"]


def test_failed_test_stage_can_rewind_to_external_develop_fallback(session_factory):
    user_id = uuid.uuid4()
    task_id = uuid.uuid4()
    workflow_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=user_id,
            github_user_id=8_000_000 + uuid.uuid4().int % 900_000,
            github_login=f"handoff-test-{uuid.uuid4().hex[:8]}",
            access_status="approved",
        )
        task = ContributionTask(
            id=task_id,
            user_id=user_id,
            repository_full_name="example/project",
            issue_number=43,
            github_url="https://github.com/example/project/issues/43",
            pinned_commit_sha="b" * 40,
            title="Repair failed validation",
            task_description="Fix the validation failure.",
            state="awaiting_review",
            validation_results={"overall_status": "failed"},
            patch_metadata={
                "diff_text": "--- /dev/null\n+++ b/src/example.py\n@@ -0,0 +1 @@\n+bad = True\n",
                "patch_sha256": "c" * 64,
                "artifacts": [],
            },
            execution_plan={"files_likely_to_change": ["src"]},
            scope_controls={"allowed_paths": ["src"]},
        )
        workflow = ContributionWorkflow(
            id=workflow_id,
            task_id=task_id,
            user_id=user_id,
            status="failed",
            current_stage="Test",
            autonomy_policy="review_before_submit",
            policy_version=1,
            correlation_id=uuid.uuid4().hex,
            last_error="Validation did not pass after repair attempts.",
        )
        test_run = WorkflowStageRun(
            id=uuid.uuid4(),
            workflow_id=workflow_id,
            stage_name="Test",
            attempt=1,
            status="failed",
            idempotency_key=f"test-failed-test:{uuid.uuid4().hex}",
            input_data={},
            evidence={},
            error_detail="Validation did not pass.",
        )
        session.add(user)
        session.flush()
        session.add_all([task, workflow, test_run])
        session.commit()
        result = request_external_executor_fallback(
            session,
            task=task,
            workflow=workflow,
            user_id=user_id,
            token_id=uuid.uuid4(),
        )
        assert result["status"] == "queued"
        assert result["current_stage"] == "Develop"
        assert task.state == "awaiting_execution"
        assert task.patch_metadata is None
        assert task.validation_results is None
