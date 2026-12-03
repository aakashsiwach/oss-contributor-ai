"""Bounded, dependency-aware orchestration for user-configured contribution agents.

The orchestrator only coordinates model calls. It never executes profile tools, shell
commands, repository writes, or GitHub mutations; those remain behind the existing
sandbox and human-approval boundaries.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

AGENT_ORDER = (
    "research",
    "issue_qualification",
    "repository_analysis",
    "planning",
    "coding",
    "testing",
    "code_review",
)

DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "research": (),
    "issue_qualification": (),
    "repository_analysis": ("research",),
    "planning": ("issue_qualification", "repository_analysis"),
    "coding": ("planning",),
    "testing": ("coding",),
    "code_review": ("testing",),
}

# This is a capability ceiling, not a tool implementation or grant of execution.
ROLE_TOOL_CEILINGS: dict[str, frozenset[str]] = {
    "research": frozenset({"github.read", "issue.search", "repository.inspect"}),
    "issue_qualification": frozenset({"github.read", "issue.search"}),
    "repository_analysis": frozenset({"repository.inspect", "repository.read", "security.scan"}),
    "planning": frozenset({"repository.read", "issue.read"}),
    "coding": frozenset({"repository.read", "sandbox.write"}),
    "testing": frozenset({"repository.read", "sandbox.test"}),
    "code_review": frozenset({"repository.read", "diff.read", "security.scan"}),
}

MAX_CONTEXT_CHARS = 64_000
MAX_OUTPUT_CHARS = 20_000
MAX_AGENTS = 7


class OrchestrationError(ValueError):
    """Raised when a workflow violates orchestration policy or a stage fails."""


class WorkflowBudgetExceeded(OrchestrationError):
    """Raised when aggregate workflow limits are exceeded."""


@dataclass(frozen=True)
class AgentConfig:
    role: str
    instructions: str = ""
    allowed_tools: tuple[str, ...] = ()
    context_budget: int = 16_000
    max_output_tokens: int = 2_048
    max_wall_seconds: int = 60
    max_cost_usd: float = 1.0
    enabled: bool = True


@dataclass(frozen=True)
class AgentInvocation:
    role: str
    instructions: str
    allowed_tools: tuple[str, ...]
    context: Mapping[str, Any]
    prior_outputs: Mapping[str, Mapping[str, Any]]
    max_output_tokens: int


@dataclass(frozen=True)
class AgentResult:
    output: Mapping[str, Any]
    provider: str = "unknown"
    model: str = "unknown"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


@dataclass(frozen=True)
class AgentStepResult:
    role: str
    status: str
    output: Mapping[str, Any] = field(default_factory=dict)
    provider: str = "unknown"
    model: str = "unknown"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    attempts: int = 0


@dataclass(frozen=True)
class WorkflowResult:
    status: str
    steps: tuple[AgentStepResult, ...]
    total_tokens: int
    total_cost_usd: float
    latency_ms: int


AgentRunner = Callable[[AgentInvocation], Awaitable[AgentResult]]
Retryable = Callable[[BaseException], bool]


def _validate_config(config: AgentConfig) -> None:
    if config.role not in DEPENDENCIES:
        raise OrchestrationError(f"Unsupported agent role: {config.role}")
    if not config.enabled:
        raise OrchestrationError(f"Agent is disabled: {config.role}")
    if config.context_budget < 1 or config.context_budget > 65_536:
        raise OrchestrationError(f"Invalid context budget for {config.role}")
    if config.max_output_tokens < 1 or config.max_output_tokens > 8_192:
        raise OrchestrationError(f"Invalid output budget for {config.role}")
    if config.max_wall_seconds < 1 or config.max_wall_seconds > 300:
        raise OrchestrationError(f"Invalid wall-time budget for {config.role}")
    if config.max_cost_usd < 0 or config.max_cost_usd > 25:
        raise OrchestrationError(f"Invalid cost budget for {config.role}")
    if len(set(config.allowed_tools)) != len(config.allowed_tools):
        raise OrchestrationError(f"Duplicate tool permission for {config.role}")
    if not set(config.allowed_tools).issubset(ROLE_TOOL_CEILINGS[config.role]):
        raise OrchestrationError(f"Tool permission exceeds role ceiling for {config.role}")


def _safe_context(context: Mapping[str, Any]) -> dict[str, Any]:
    """Serialize context defensively and cap it before passing it to an agent."""
    try:
        encoded = json.dumps(context, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise OrchestrationError("Workflow context must be JSON serializable") from exc
    if len(encoded) > MAX_CONTEXT_CHARS:
        raise OrchestrationError("Workflow context exceeds the 64,000 character limit")
    return dict(context)


def _safe_output(output: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(output, Mapping):
        raise OrchestrationError("Agent response must be a JSON object")
    try:
        encoded = json.dumps(output, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise OrchestrationError("Agent response must be JSON serializable") from exc
    if len(encoded) > MAX_OUTPUT_CHARS:
        raise OrchestrationError("Agent response exceeds the 20,000 character limit")
    return dict(output)


async def run_agent_workflow(
    *,
    configs: list[AgentConfig],
    context: Mapping[str, Any],
    runner: AgentRunner,
    max_total_seconds: int = 600,
    max_total_cost_usd: float = 5.0,
    max_parallel: int = 3,
    max_attempts: int = 2,
    retryable: Retryable | None = None,
) -> WorkflowResult:
    """Run configured agents in DAG order with bounded parallelism and shared context.

    Only explicitly configured roles run. Dependencies omitted from the config are
    treated as unavailable, so dependent roles are rejected instead of silently
    receiving incomplete inputs.
    """
    if not 1 <= max_total_seconds <= 900:
        raise OrchestrationError("Total workflow time must be between 1 and 900 seconds")
    if not 0 <= max_total_cost_usd <= 25:
        raise OrchestrationError("Total workflow cost must be between 0 and 25 USD")
    if not 1 <= max_parallel <= 4:
        raise OrchestrationError("Parallelism must be between 1 and 4")
    if not 1 <= max_attempts <= 3:
        raise OrchestrationError("Attempts must be between 1 and 3")
    if not configs or len(configs) > MAX_AGENTS:
        raise OrchestrationError("Configure between 1 and 7 agents")
    if len({item.role for item in configs}) != len(configs):
        raise OrchestrationError("Each agent role may appear only once")

    by_role = {item.role: item for item in configs}
    for config in configs:
        _validate_config(config)
        missing = set(DEPENDENCIES[config.role]) - set(by_role)
        if missing:
            raise OrchestrationError(
                f"{config.role} requires configured dependencies: {', '.join(sorted(missing))}"
            )

    safe_context = _safe_context(context)
    semaphore = asyncio.Semaphore(max_parallel)
    started = time.monotonic()
    steps: dict[str, AgentStepResult] = {}
    pending = set(by_role)
    total_cost = 0.0
    total_tokens = 0

    async def execute(config: AgentConfig) -> AgentStepResult:
        agent_started = time.monotonic()
        invocation = AgentInvocation(
            role=config.role,
            instructions=config.instructions[:4_000],
            # The profile can narrow capabilities, never expand the role ceiling.
            allowed_tools=tuple(
                tool for tool in config.allowed_tools if tool in ROLE_TOOL_CEILINGS[config.role]
            ),
            context=safe_context,
            prior_outputs={role: steps[role].output for role in DEPENDENCIES[config.role]},
            max_output_tokens=config.max_output_tokens,
        )
        last_error: BaseException | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                async with semaphore:
                    async with asyncio.timeout(config.max_wall_seconds):
                        result = await runner(invocation)
                output = _safe_output(result.output)
                if min(result.prompt_tokens, result.completion_tokens) < 0 or result.cost_usd < 0:
                    raise OrchestrationError("Provider returned invalid usage metadata")
                if result.prompt_tokens > config.context_budget:
                    raise WorkflowBudgetExceeded(f"{config.role} exceeded its context budget")
                if result.completion_tokens > config.max_output_tokens:
                    raise WorkflowBudgetExceeded(f"{config.role} exceeded its output token budget")
                if result.cost_usd > config.max_cost_usd:
                    raise WorkflowBudgetExceeded(f"{config.role} exceeded its cost budget")
                return AgentStepResult(
                    role=config.role,
                    status="completed",
                    output=output,
                    provider=result.provider,
                    model=result.model,
                    prompt_tokens=result.prompt_tokens,
                    completion_tokens=result.completion_tokens,
                    cost_usd=result.cost_usd,
                    latency_ms=int((time.monotonic() - agent_started) * 1000),
                    attempts=attempt,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last_error = exc
                if retryable is None or not retryable(exc) or attempt == max_attempts:
                    raise OrchestrationError(f"{config.role} stage failed") from exc
        raise OrchestrationError(f"{config.role} stage failed") from last_error

    try:
        async with asyncio.timeout(max_total_seconds):
            while pending:
                ready = [
                    role
                    for role in AGENT_ORDER
                    if role in pending
                    and all(
                        dep in steps and steps[dep].status == "completed"
                        for dep in DEPENDENCIES[role]
                    )
                ]
                if not ready:
                    raise OrchestrationError("Workflow dependency graph cannot make progress")
                batch = await asyncio.gather(*(execute(by_role[role]) for role in ready))
                batch_cost = sum(item.cost_usd for item in batch)
                batch_tokens = sum(item.prompt_tokens + item.completion_tokens for item in batch)
                if total_cost + batch_cost > max_total_cost_usd:
                    raise WorkflowBudgetExceeded("Workflow exceeded its aggregate cost budget")
                for item in batch:
                    steps[item.role] = item
                    pending.remove(item.role)
                total_cost += batch_cost
                total_tokens += batch_tokens
    except TimeoutError as exc:
        raise WorkflowBudgetExceeded("Workflow exceeded its total wall-time budget") from exc

    ordered = tuple(steps[role] for role in AGENT_ORDER if role in steps)
    return WorkflowResult(
        status="completed",
        steps=ordered,
        total_tokens=total_tokens,
        total_cost_usd=round(total_cost, 8),
        latency_ms=int((time.monotonic() - started) * 1000),
    )
