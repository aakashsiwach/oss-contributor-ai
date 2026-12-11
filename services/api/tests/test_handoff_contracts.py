from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.coding_executor import get_coding_executor
from app.handoff_contracts import (
    StageHandoff,
    TaskSourceContract,
    build_stage_completion,
    build_stage_handoff,
    build_task_contract,
)


def _task():
    return SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        issue_number=17,
        github_url="https://github.com/example/project/issues/17",
        repository_full_name="example/project",
        pinned_commit_sha="a" * 40,
        execution_plan={
            "files_likely_to_change": ["src/parser.py"],
            "files_must_not_change": [".github/workflows/**"],
        },
        scope_controls={"allowed_paths": ["src/parser.py", "tests/test_parser.py"]},
        budget={"max_tokens": 12000, "max_wall_seconds": 300, "max_retries": 2},
    )


def _workflow(task):
    return SimpleNamespace(
        id=uuid.uuid4(),
        task_id=task.id,
        user_id=task.user_id,
        autonomy_policy="review_before_submit",
        max_retries=2,
    )


def test_task_contract_projects_persisted_scope_budget_and_submission_policy():
    task = _task()
    workflow = _workflow(task)
    context = SimpleNamespace(
        repo_map={"default_branch": "main"},
        detected_stack={"test_commands": ["pytest -q"]},
    )

    contract = build_task_contract(task, workflow, context)

    assert contract.contract_version == "1"
    assert contract.task_id == task.id
    assert contract.owner_user_id == task.user_id
    assert contract.repository.base_ref == "main"
    assert contract.repository.base_commit_sha == task.pinned_commit_sha
    assert contract.scope.allowed_paths == ["src/parser.py", "tests/test_parser.py"]
    assert contract.scope.blocked_paths == [".github/workflows/**"]
    assert contract.execution.implementation_owner == "oss_agent"
    assert contract.execution.fallback_order == []
    assert contract.validation.commands == ["pytest -q"]
    assert contract.submission.require_human_approval is True
    assert contract.submission.draft_only is True
    assert contract.submission.auto_merge is False


def test_stage_handoff_is_versioned_and_contains_bounded_execution_metadata():
    task = _task()
    workflow = _workflow(task)
    handoff = build_stage_handoff(
        task,
        workflow,
        stage="Develop",
        handoff_id="handoff-0001",
    )

    assert handoff.contract_version == "1"
    assert handoff.task_id == task.id
    assert handoff.workflow_id == workflow.id
    assert handoff.stage_run_id is None
    assert handoff.executor == "oss_agent"
    assert handoff.handoff_reason == "next_stage"
    assert handoff.action == "execute_stage"
    assert handoff.allowed_paths == ["src/parser.py", "tests/test_parser.py"]
    assert handoff.budget == {
        "max_tokens": 12000,
        "max_wall_seconds": 300,
        "max_retries": 2,
    }
    assert handoff.expected_output == ["patch_digest", "changed_files"]
    task.context_id = uuid.uuid4()
    task.coding_checkpoint = {"run_id": "coding-run-1"}
    context_handoff = build_stage_handoff(
        task,
        workflow,
        stage="Understand",
        handoff_id="handoff-context-0001",
    )
    assert context_handoff.input_artifact_ids == [
        f"repo-context:{task.context_id}",
        f"task-checkpoint:{task.id}",
    ]
    retry_handoff = build_stage_handoff(
        task,
        workflow,
        stage="Develop",
        handoff_id="handoff-retry-0001",
        attempt=2,
    )
    assert retry_handoff.handoff_reason == "retry_or_recovery"


def test_handoff_rejects_path_traversal_and_untrusted_executor():
    task = _task()
    workflow = _workflow(task)
    handoff = build_stage_handoff(
        task,
        workflow,
        stage="Develop",
        handoff_id="handoff-0002",
    )
    for unsafe_path in ("../secrets.env", "C:/secrets.env", "src//secret.py"):
        payload = handoff.model_dump(mode="python")
        payload["allowed_paths"] = [unsafe_path]
        with pytest.raises(ValidationError):
            StageHandoff.model_validate(payload)

    payload = handoff.model_dump(mode="python")
    payload["executor"] = "shell"
    with pytest.raises(ValidationError):
        StageHandoff.model_validate(payload)


def test_stage_completion_binds_output_to_exact_handoff():
    task = _task()
    workflow = _workflow(task)
    handoff = build_stage_handoff(
        task,
        workflow,
        stage="Develop",
        handoff_id="handoff-0003",
        stage_run_id=uuid.uuid4(),
    )

    completion = build_stage_completion(
        handoff,
        output_data={
            "patch_sha256": "b" * 64,
            "changed_files": ["src/parser.py"],
            "patch_artifact_ids": [str(uuid.uuid4())],
        },
        evidence={"sandbox_execution": True},
    )

    assert completion.task_id == task.id
    assert completion.workflow_id == workflow.id
    assert completion.stage_run_id == handoff.stage_run_id
    assert completion.handoff_id == handoff.handoff_id
    assert completion.status == "succeeded"
    assert completion.patch_sha256 == "b" * 64
    assert completion.changed_files == ["src/parser.py"]
    assert len(completion.patch_artifact_ids) == 1


def test_task_source_rejects_noncanonical_issue_url_and_invalid_repo_name():
    with pytest.raises(ValidationError, match="exact GitHub issue"):
        TaskSourceContract(
            repository="example/project",
            issue_number=17,
            issue_url="https://evil.example/example/project/issues/17",
        )
    with pytest.raises(ValidationError, match="valid owner/repository"):
        TaskSourceContract(
            repository="../project",
            issue_number=17,
            issue_url="https://github.com/example/project/issues/17",
        )


def test_stage_handoff_clamps_task_budget_to_platform_limits():
    task = _task()
    task.budget = {
        "max_tokens": 999_999,
        "max_wall_seconds": 99_999,
        "max_retries": 99,
    }
    handoff = build_stage_handoff(
        task,
        _workflow(task),
        stage="Develop",
        handoff_id="handoff-budget-0001",
    )
    assert handoff.budget == {
        "max_tokens": 200_000,
        "max_wall_seconds": 3600,
        "max_retries": 2,
    }


def test_stage_completion_rejects_invalid_patch_digest():
    task = _task()
    workflow = _workflow(task)
    handoff = build_stage_handoff(
        task,
        workflow,
        stage="Develop",
        handoff_id="handoff-0004",
        stage_run_id=uuid.uuid4(),
    )
    with pytest.raises(ValidationError, match="SHA-256"):
        build_stage_completion(
            handoff,
            output_data={"patch_sha256": "not-a-digest"},
            evidence={},
        )


def test_coding_executor_registry_fails_closed_for_unregistered_executor():
    assert get_coding_executor("oss_agent").name == "oss_agent"
    with pytest.raises(ValueError, match="not configured"):
        get_coding_executor("unregistered_agent")
