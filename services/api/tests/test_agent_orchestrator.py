import asyncio

import pytest

from app.agent_orchestrator import (
    AgentConfig,
    AgentResult,
    OrchestrationError,
    WorkflowBudgetExceeded,
    run_agent_workflow,
)


def test_workflow_runs_independent_agents_in_parallel_and_respects_dependencies():
    async def scenario():
        completed = set()
        active = 0
        max_active = 0

        async def runner(invocation):
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            completed.add(invocation.role)
            if invocation.role == "repository_analysis":
                assert "research" in invocation.prior_outputs
            if invocation.role == "planning":
                assert {"issue_qualification", "repository_analysis"} == set(
                    invocation.prior_outputs
                )
            return AgentResult(
                output={"role": invocation.role},
                prompt_tokens=10,
                completion_tokens=5,
                cost_usd=0.01,
            )

        configs = [
            AgentConfig(role=role, allowed_tools=())
            for role in (
                "research",
                "issue_qualification",
                "repository_analysis",
                "planning",
                "coding",
                "testing",
                "code_review",
            )
        ]
        result = await run_agent_workflow(
            configs=configs,
            context={"issue": "untrusted issue body"},
            runner=runner,
            max_parallel=2,
        )
        assert result.status == "completed"
        assert len(result.steps) == 7
        assert max_active <= 2
        assert result.total_tokens == 105
        assert result.total_cost_usd == pytest.approx(0.07)

    asyncio.run(scenario())


def test_workflow_rejects_missing_dependencies_and_escalated_tools():
    async def runner(_):
        return AgentResult(output={})

    with pytest.raises(OrchestrationError, match="requires configured dependencies"):
        asyncio.run(
            run_agent_workflow(
                configs=[AgentConfig(role="planning")],
                context={},
                runner=runner,
            )
        )

    with pytest.raises(OrchestrationError, match="exceeds role ceiling"):
        asyncio.run(
            run_agent_workflow(
                configs=[AgentConfig(role="research", allowed_tools=("sandbox.write",))],
                context={},
                runner=runner,
            )
        )


def test_workflow_enforces_per_agent_and_aggregate_budgets():
    async def expensive(_):
        return AgentResult(output={"ok": True}, cost_usd=0.6)

    with pytest.raises(WorkflowBudgetExceeded, match="aggregate cost"):
        asyncio.run(
            run_agent_workflow(
                configs=[AgentConfig(role="research", max_cost_usd=1.0)],
                context={},
                runner=expensive,
                max_total_cost_usd=0.5,
            )
        )


def test_workflow_retries_only_errors_marked_retryable():
    async def scenario():
        attempts = 0

        async def flaky(_):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise ConnectionError("temporary")
            return AgentResult(output={"ok": True})

        result = await run_agent_workflow(
            configs=[AgentConfig(role="research")],
            context={},
            runner=flaky,
            retryable=lambda error: isinstance(error, ConnectionError),
        )
        assert result.steps[0].attempts == 2
        assert attempts == 2

    asyncio.run(scenario())


def test_workflow_rejects_oversized_context_before_calling_provider():
    called = False

    async def runner(_):
        nonlocal called
        called = True
        return AgentResult(output={})

    with pytest.raises(OrchestrationError, match="64,000"):
        asyncio.run(
            run_agent_workflow(
                configs=[AgentConfig(role="research")],
                context={"payload": "x" * 65_000},
                runner=runner,
            )
        )
    assert called is False
