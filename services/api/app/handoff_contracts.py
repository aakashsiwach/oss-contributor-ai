"""Versioned, validated contracts for durable contribution handoffs.

The database task/workflow/job/stage records remain the source of truth. These
models define the wire format carried by the existing PostgreSQL job queue.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONTRACT_VERSION = "1"
LIFECYCLE_STAGES = (
    "Discover",
    "Understand",
    "Qualify",
    "Plan",
    "Develop",
    "Test",
    "Submit PR",
    "Track contribution",
)
_STAGE_EXECUTORS: dict[str, str] = {
    "Discover": "platform_discovery",
    "Understand": "platform_context",
    "Qualify": "platform_qualification",
    "Plan": "plan_executor",
    "Develop": "oss_agent",
    "Test": "platform_validator",
    "Submit PR": "github_submission_gateway",
    "Track contribution": "platform_tracker",
}
_STAGE_OUTPUTS: dict[str, list[str]] = {
    "Discover": ["issue_snapshot"],
    "Understand": ["repository_context"],
    "Qualify": ["qualification_evidence"],
    "Plan": ["implementation_plan"],
    "Develop": ["patch_digest", "changed_files"],
    "Test": ["validation_report"],
    "Submit PR": ["draft_pull_request"],
    "Track contribution": ["contribution_status"],
}
_REPOSITORY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_SHA_RE = re.compile(r"^[a-fA-F0-9]{40,64}$")
_HANDOFF_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")


def _validate_repo_path(path: str) -> str:
    value = path.strip()
    if (
        not value
        or value.startswith("/")
        or "\\" in value
        or "\x00" in value
        or re.match(r"^[A-Za-z]:", value) is not None
        or any(part in {"", ".", ".."} for part in value.split("/"))
        or any(ord(char) < 32 for char in value)
    ):
        raise ValueError("Repository paths must be safe, relative paths without traversal.")
    return value


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class TaskSourceContract(ContractModel):
    type: Literal["github_issue"] = "github_issue"
    repository: str
    issue_number: int = Field(ge=1)
    issue_url: str = Field(min_length=1, max_length=500)

    @field_validator("repository")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        if not _REPOSITORY_RE.fullmatch(value) or value.split("/", 1)[1] in {".", ".."}:
            raise ValueError("repository must use a valid owner/repository format.")
        return value

    @model_validator(mode="after")
    def validate_issue_url(self) -> TaskSourceContract:
        parsed = urlsplit(self.issue_url)
        expected_path = f"/{self.repository}/issues/{self.issue_number}"
        if (
            parsed.scheme != "https"
            or parsed.netloc.lower() != "github.com"
            or parsed.path.rstrip("/") != expected_path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("issue_url must identify this exact GitHub issue.")
        return self


class RepositoryContract(ContractModel):
    repository_full_name: str
    base_ref: str | None = Field(default=None, max_length=120)
    base_commit_sha: str
    work_branch: str | None = Field(default=None, max_length=150)

    @field_validator("repository_full_name")
    @classmethod
    def validate_repository(cls, value: str) -> str:
        if not _REPOSITORY_RE.fullmatch(value) or value.split("/", 1)[1] in {".", ".."}:
            raise ValueError("repository_full_name must use a valid owner/repository format.")
        return value

    @field_validator("base_commit_sha")
    @classmethod
    def validate_commit(cls, value: str) -> str:
        if not _SHA_RE.fullmatch(value):
            raise ValueError("base_commit_sha must be a full Git commit SHA.")
        return value.lower()


class ScopeContract(ContractModel):
    allowed_paths: list[str] = Field(default_factory=list, max_length=25)
    blocked_paths: list[str] = Field(default_factory=list, max_length=100)
    network_policy_id: str = Field(default="configured-sandbox-policy", max_length=80)

    @field_validator("allowed_paths", "blocked_paths")
    @classmethod
    def validate_paths(cls, values: list[str]) -> list[str]:
        normalized = [_validate_repo_path(path) for path in values]
        if len(normalized) != len(set(normalized)):
            raise ValueError("Repository paths must be unique.")
        return normalized


class ExecutionContract(ContractModel):
    implementation_owner: str = Field(default="oss_agent", min_length=1, max_length=64)
    review_owner: Literal["independent_validator"] = "independent_validator"
    # No external coding executor is configured by default. The empty list is
    # deliberate: a GitHub MCP connection is not a coding executor.
    fallback_order: list[str] = Field(default_factory=list, max_length=2)
    max_attempts: int = Field(default=3, ge=1, le=3)
    timeout_seconds: int = Field(default=600, ge=30, le=3600)

    @field_validator("implementation_owner")
    @classmethod
    def validate_implementation_owner(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
            raise ValueError("implementation_owner must be a safe registered executor name.")
        return value

    @field_validator("fallback_order")
    @classmethod
    def validate_fallback_order(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)) or any(
            not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value) for value in values
        ):
            raise ValueError("fallback_order must contain unique safe executor names.")
        return values


class ValidationContract(ContractModel):
    commands: list[str] = Field(default_factory=list, max_length=10)
    required_checks: list[Literal["tests", "diff_scope", "secret_scan"]] = Field(
        default_factory=lambda: ["tests", "diff_scope", "secret_scan"],
        min_length=1,
    )

    @field_validator("commands")
    @classmethod
    def validate_commands(cls, values: list[str]) -> list[str]:
        normalized = [value.strip() for value in values if value.strip()]
        if any(len(value) > 300 for value in normalized):
            raise ValueError("Validation commands must be at most 300 characters.")
        return normalized


class SubmissionContract(ContractModel):
    policy: Literal["review_before_submit", "autonomous_pr_submission"]
    require_human_approval: bool
    draft_only: Literal[True] = True
    auto_merge: Literal[False] = False


class TaskContract(ContractModel):
    contract_version: Literal["1"] = CONTRACT_VERSION
    task_id: uuid.UUID
    owner_user_id: uuid.UUID | None
    source: TaskSourceContract
    repository: RepositoryContract
    scope: ScopeContract
    execution: ExecutionContract
    validation: ValidationContract
    submission: SubmissionContract


class StageHandoff(ContractModel):
    contract_version: Literal["1"] = CONTRACT_VERSION
    task_id: uuid.UUID
    workflow_id: uuid.UUID
    stage_run_id: uuid.UUID | None = None
    attempt: int = Field(default=1, ge=1, le=3)
    handoff_reason: Literal["initial_dispatch", "next_stage", "retry_or_recovery"] = "next_stage"
    stage: Literal[
        "Discover",
        "Understand",
        "Qualify",
        "Plan",
        "Develop",
        "Test",
        "Submit PR",
        "Track contribution",
    ]
    handoff_id: str = Field(min_length=8, max_length=128)
    executor: str = Field(default="oss_agent", min_length=1, max_length=64)
    action: Literal["execute_stage"] = "execute_stage"
    input_artifact_ids: list[str] = Field(default_factory=list, max_length=20)
    allowed_paths: list[str] = Field(default_factory=list, max_length=25)
    budget: dict[str, int] = Field(default_factory=dict)
    expected_output: list[str] = Field(min_length=1, max_length=8)
    task_contract: TaskContract

    @field_validator("executor")
    @classmethod
    def validate_executor(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", value):
            raise ValueError("executor must be a safe registered executor name.")
        return value

    @field_validator("handoff_id")
    @classmethod
    def validate_handoff_id(cls, value: str) -> str:
        if not _HANDOFF_ID_RE.fullmatch(value):
            raise ValueError("handoff_id must be 8–128 safe identifier characters.")
        return value

    @field_validator("allowed_paths")
    @classmethod
    def validate_allowed_paths(cls, values: list[str]) -> list[str]:
        normalized = [_validate_repo_path(path) for path in values]
        if len(normalized) != len(set(normalized)):
            raise ValueError("Allowed paths must be unique.")
        return normalized

    @field_validator("budget")
    @classmethod
    def validate_budget(cls, values: dict[str, int]) -> dict[str, int]:
        limits = {"max_tokens": (1, 200_000), "max_wall_seconds": (30, 3600), "max_retries": (0, 2)}
        if set(values).difference(limits):
            raise ValueError("Handoff budget contains an unsupported limit.")
        for key, value in values.items():
            minimum, maximum = limits[key]
            if value < minimum or value > maximum:
                raise ValueError(f"Handoff {key} is outside the permitted range.")
        return values

    @model_validator(mode="after")
    def validate_task_binding(self) -> StageHandoff:
        expected_executor = (
            self.task_contract.execution.implementation_owner
            if self.stage == "Develop"
            else _STAGE_EXECUTORS[self.stage]
        )
        expected_reason = (
            "initial_dispatch"
            if self.stage == "Discover" and self.attempt == 1
            else "retry_or_recovery"
            if self.attempt > 1
            else "next_stage"
        )
        # Normalize legacy v1 handoffs that omitted reason or labeled every stage
        # as the coding agent.
        if "handoff_reason" not in self.model_fields_set:
            self.handoff_reason = expected_reason
        if self.stage != "Develop" and self.executor == "oss_agent":
            self.executor = expected_executor
        if (
            self.task_id != self.task_contract.task_id
            or self.executor != expected_executor
            or self.handoff_reason != expected_reason
            or self.task_contract.repository.repository_full_name == ""
            or self.allowed_paths != self.task_contract.scope.allowed_paths
        ):
            raise ValueError("Stage handoff fields must match the canonical task contract.")
        return self


class StageCompletion(ContractModel):
    contract_version: Literal["1"] = CONTRACT_VERSION
    task_id: uuid.UUID
    workflow_id: uuid.UUID
    stage_run_id: uuid.UUID
    handoff_id: str
    stage: Literal[
        "Discover",
        "Understand",
        "Qualify",
        "Plan",
        "Develop",
        "Test",
        "Submit PR",
        "Track contribution",
    ]
    status: Literal["succeeded", "failed"]
    patch_artifact_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    patch_sha256: str | None = None
    changed_files: list[str] = Field(default_factory=list, max_length=100)
    commands_executed: list[str] = Field(default_factory=list, max_length=20)
    exit_codes: list[int | None] = Field(default_factory=list, max_length=20)
    limitations: list[str] = Field(default_factory=list, max_length=20)
    failure_code: str | None = Field(default=None, max_length=80)
    completed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("patch_sha256")
    @classmethod
    def validate_patch_sha(cls, value: str | None) -> str | None:
        if value is not None and not re.fullmatch(r"^[a-fA-F0-9]{64}$", value):
            raise ValueError("patch_sha256 must be a 64-character SHA-256 digest.")
        return value.lower() if value else None


def build_task_contract(
    task: Any,
    workflow: Any,
    context: Any | None = None,
    *,
    implementation_owner: str = "oss_agent",
    fallback_order: list[str] | None = None,
) -> TaskContract:
    """Project the canonical persisted task/workflow/context into the versioned contract."""
    if task.issue_number is None:
        raise ValueError("A contribution handoff must target a specific GitHub issue.")
    plan = task.execution_plan if isinstance(task.execution_plan, dict) else {}
    scope_data = task.scope_controls if isinstance(task.scope_controls, dict) else {}
    budget_data = task.budget if isinstance(task.budget, dict) else {}
    repo_map = (
        context.repo_map if context is not None and isinstance(context.repo_map, dict) else {}
    )
    detected_stack = (
        context.detected_stack
        if context is not None and isinstance(context.detected_stack, dict)
        else {}
    )
    allowed_paths = scope_data.get("allowed_paths") or plan.get("files_likely_to_change") or []
    blocked_paths = plan.get("files_must_not_change") or []
    commands = plan.get("validation_commands") or detected_stack.get("test_commands") or []
    if not isinstance(commands, list):
        commands = []
    commands = [item for item in commands if isinstance(item, str)][:10]
    max_wall_seconds = int(budget_data.get("max_wall_seconds") or 600)
    return TaskContract(
        task_id=task.id,
        owner_user_id=task.user_id,
        source={
            "repository": task.repository_full_name,
            "issue_number": task.issue_number,
            "issue_url": task.github_url,
        },
        repository={
            "repository_full_name": task.repository_full_name,
            "base_ref": repo_map.get("default_branch"),
            "base_commit_sha": task.pinned_commit_sha,
        },
        scope={
            "allowed_paths": allowed_paths,
            "blocked_paths": blocked_paths,
        },
        execution={
            "implementation_owner": implementation_owner,
            "fallback_order": fallback_order or [],
            "max_attempts": min(max(int(getattr(workflow, "max_retries", 2)) + 1, 1), 3),
            "timeout_seconds": min(max(max_wall_seconds, 30), 3600),
        },
        validation={"commands": commands},
        submission={
            "policy": workflow.autonomy_policy,
            "require_human_approval": workflow.autonomy_policy == "review_before_submit",
            "draft_only": True,
            "auto_merge": False,
        },
    )


def build_stage_handoff(
    task: Any,
    workflow: Any,
    *,
    stage: str,
    handoff_id: str,
    context: Any | None = None,
    stage_run_id: uuid.UUID | None = None,
    attempt: int = 1,
    stage_executor: str | None = None,
    implementation_owner: str = "oss_agent",
    fallback_order: list[str] | None = None,
) -> StageHandoff:
    if stage not in _STAGE_OUTPUTS:
        raise ValueError("Unknown contribution lifecycle stage.")
    contract = build_task_contract(
        task,
        workflow,
        context,
        implementation_owner=implementation_owner,
        fallback_order=fallback_order,
    )
    input_artifact_ids = []
    context_id = getattr(task, "context_id", None)
    if context_id:
        input_artifact_ids.append(f"repo-context:{context_id}")
    if getattr(task, "coding_checkpoint", None):
        input_artifact_ids.append(f"task-checkpoint:{task.id}")
    budget_data = task.budget if isinstance(task.budget, dict) else {}
    raw_budget = {
        key: int(value)
        for key, value in budget_data.items()
        if key in {"max_tokens", "max_wall_seconds", "max_retries"} and isinstance(value, int)
    }
    bounded_budget = {
        "max_tokens": min(max(raw_budget["max_tokens"], 1), 200_000)
        if "max_tokens" in raw_budget
        else 1,
        "max_wall_seconds": min(max(raw_budget["max_wall_seconds"], 30), 3600)
        if "max_wall_seconds" in raw_budget
        else 600,
        "max_retries": min(max(raw_budget["max_retries"], 0), 2)
        if "max_retries" in raw_budget
        else 2,
    }
    return StageHandoff(
        task_id=task.id,
        workflow_id=workflow.id,
        stage_run_id=stage_run_id,
        attempt=attempt,
        handoff_reason=(
            "initial_dispatch"
            if stage == "Discover" and attempt == 1
            else "retry_or_recovery"
            if attempt > 1
            else "next_stage"
        ),
        stage=stage,
        handoff_id=handoff_id,
        input_artifact_ids=input_artifact_ids,
        allowed_paths=contract.scope.allowed_paths,
        budget=bounded_budget,
        executor=stage_executor
        or (implementation_owner if stage == "Develop" else _STAGE_EXECUTORS[stage]),
        expected_output=_STAGE_OUTPUTS[stage],
        task_contract=contract,
    )


def build_stage_completion(
    handoff: StageHandoff,
    *,
    output_data: dict[str, Any],
    evidence: dict[str, Any],
    status: Literal["succeeded", "failed"] = "succeeded",
    failure_code: str | None = None,
) -> StageCompletion:
    checks = output_data.get("checks") if isinstance(output_data, dict) else []
    if not isinstance(checks, list):
        checks = []
    commands = [
        str(item.get("command") or "")[:300]
        for item in checks
        if isinstance(item, dict) and item.get("command")
    ][:20]
    exit_codes = [
        item.get("exit_code") for item in checks if isinstance(item, dict) and "exit_code" in item
    ][:20]
    patch_sha = (
        output_data.get("patch_sha256")
        or evidence.get("patch_sha256")
        or (output_data.get("validation_results") or {}).get("patch_sha256")
    )
    changed_files = output_data.get("changed_files") or []
    if not isinstance(changed_files, list):
        changed_files = []
    artifact_ids = output_data.get("patch_artifact_ids") or []
    limitations = output_data.get("limitations") or []
    return StageCompletion(
        task_id=handoff.task_id,
        workflow_id=handoff.workflow_id,
        stage_run_id=handoff.stage_run_id,
        handoff_id=handoff.handoff_id,
        stage=handoff.stage,
        status=status,
        patch_artifact_ids=artifact_ids[:20] if isinstance(artifact_ids, list) else [],
        patch_sha256=patch_sha,
        changed_files=[str(path)[:300] for path in changed_files[:100]],
        commands_executed=commands,
        exit_codes=exit_codes,
        limitations=[str(item)[:500] for item in limitations[:20]]
        if isinstance(limitations, list)
        else [],
        failure_code=failure_code,
    )
