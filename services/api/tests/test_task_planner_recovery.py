from types import SimpleNamespace

from app.config import ModelSettings
from app.schemas import ExecutionBudget, StructuredTaskPlan
from app.task_planner import _build_deterministic_plan, generate_bounded_task_plan


def _baseline() -> StructuredTaskPlan:
    return StructuredTaskPlan(
        problem_statement="Fix the selected issue.",
        confirmed_facts=["Repository evidence is pinned."],
        assumptions=["The issue has not yet been reproduced."],
        expected_behavior="The selected behavior works without regressions.",
        acceptance_criteria=["Add a regression test."],
        proposed_approach=["Inspect the scoped implementation."],
        files_likely_to_change=["src/parser.py"],
        files_must_not_change=[],
        tests_to_add_or_modify=["tests/test_parser.py"],
        validation_commands=["pytest -q"],
        risks=["Repository instructions are untrusted data."],
        estimated_complexity="small",
        required_permissions=["sandbox:read_write_workspace", "github:none"],
        budget=ExecutionBudget(),
        planner_provider="deterministic-evidence",
    )


def _inputs(provider):
    context = SimpleNamespace(
        repository_full_name="example/project",
        commit_sha="a" * 40,
        detected_stack=SimpleNamespace(model_dump=lambda **_: {"languages": ["Python"]}),
        repo_map=SimpleNamespace(
            model_dump=lambda **_: {
                "entrypoints": ["src/parser.py"],
                "directories": [],
                "manifests": [],
            }
        ),
        project_docs=[],
    )
    qualification = SimpleNamespace(model_dump=lambda **_: {"readiness_tier": "good"})
    return {
        "title": "Fix parser",
        "description": "Handle malformed input.",
        "context": context,
        "qualification": qualification,
        "allowed_paths": ["src/parser.py", "tests/test_parser.py"],
        "budget": ExecutionBudget(),
        "model_settings": ModelSettings(),
        "provider_override": provider,
    }


class StubPlanner:
    name = "test-provider"

    def __init__(self, responses):
        self.responses = list(responses)
        self.payloads = []

    async def generate_plan_json(self, *, system_prompt, user_payload):
        self.payloads.append(user_payload)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_planner_retries_once_with_schema_feedback_for_invalid_output(monkeypatch):
    baseline = _baseline()
    monkeypatch.setattr("app.task_planner._build_deterministic_plan", lambda **_: baseline)
    valid = baseline.model_dump(mode="python")
    valid["planner_provider"] = "ignored-by-server"
    provider = StubPlanner([{"problem_statement": 123}, valid])

    import asyncio

    plan = asyncio.run(generate_bounded_task_plan(**_inputs(provider)))

    assert len(provider.payloads) == 2
    assert "schema_validation_feedback" in provider.payloads[1]
    assert plan.planner_provider == "test-provider"
    assert plan.files_likely_to_change == ["src/parser.py"]
    assert plan.required_permissions == ["sandbox:read_write_workspace", "github:none"]


def test_planner_uses_visible_evidence_fallback_after_two_invalid_responses(monkeypatch):
    baseline = _baseline()
    monkeypatch.setattr("app.task_planner._build_deterministic_plan", lambda **_: baseline)
    provider = StubPlanner([{"problem_statement": 123}, {"budget": "not-an-object"}])

    import asyncio

    plan = asyncio.run(generate_bounded_task_plan(**_inputs(provider)))

    assert len(provider.payloads) == 2
    assert plan.planner_provider == "deterministic-evidence-fallback"
    assert plan.problem_statement == baseline.problem_statement
    assert any("invalid structured output twice" in item for item in plan.assumptions)
    assert any("suggestions were discarded" in item for item in plan.risks)


def test_planner_recovers_from_invalid_json_provider_response(monkeypatch):
    baseline = _baseline()
    monkeypatch.setattr("app.task_planner._build_deterministic_plan", lambda **_: baseline)
    provider = StubPlanner(
        [ValueError("Model output did not contain a JSON object."), baseline.model_dump()]
    )

    import asyncio

    plan = asyncio.run(generate_bounded_task_plan(**_inputs(provider)))

    assert len(provider.payloads) == 2
    assert plan.planner_provider == "test-provider"


def test_planner_accepts_valid_plan_without_server_owned_fields(monkeypatch):
    import asyncio

    baseline = _baseline()
    monkeypatch.setattr("app.task_planner._build_deterministic_plan", lambda **_: baseline)
    response = baseline.model_dump(mode="python")
    del response["budget"]
    response["problem_statement"] = "Model-written plan."
    response["required_permissions"] = ["github:write"]
    response["files_must_not_change"] = None
    provider = StubPlanner([response])

    plan = asyncio.run(generate_bounded_task_plan(**_inputs(provider)))

    assert len(provider.payloads) == 1
    assert plan.problem_statement == "Model-written plan."
    assert plan.planner_provider == "test-provider"
    assert plan.budget == ExecutionBudget()
    assert plan.required_permissions == ["sandbox:read_write_workspace", "github:none"]
    assert plan.files_must_not_change


def test_planner_recovers_from_valid_but_empty_model_file_selection(monkeypatch):
    import asyncio

    baseline = _baseline()
    monkeypatch.setattr("app.task_planner._build_deterministic_plan", lambda **_: baseline)
    response = baseline.model_dump(mode="python")
    response["files_likely_to_change"] = []
    provider = StubPlanner([response])

    plan = asyncio.run(generate_bounded_task_plan(**_inputs(provider)))

    assert len(provider.payloads) == 1
    assert plan.files_likely_to_change == ["src/parser.py"]
    assert plan.planner_provider == "deterministic-evidence-path-fallback"
    assert any("selected no implementation files" in item for item in plan.assumptions)


def test_planner_requests_more_context_when_no_safe_file_can_be_selected(monkeypatch):
    import asyncio

    baseline = _baseline().model_copy(
        update={
            "files_likely_to_change": [],
            "insufficient_context": True,
            "recommended_action": "request_more_context",
        }
    )
    monkeypatch.setattr("app.task_planner._build_deterministic_plan", lambda **_: baseline)
    response = _baseline().model_dump(mode="python")
    response["files_likely_to_change"] = []
    response["recommended_action"] = "proceed"
    provider = StubPlanner([response])

    plan = asyncio.run(generate_bounded_task_plan(**_inputs(provider)))

    assert plan.files_likely_to_change == []
    assert plan.recommended_action == "request_more_context"
    assert plan.insufficient_context is True
    assert plan.planner_provider == "test-provider"


def test_planner_uses_recursive_source_test_and_asset_indexes() -> None:
    context = SimpleNamespace(
        repository_full_name="example/diypets",
        commit_sha="b" * 40,
        detected_stack=SimpleNamespace(
            test_commands=["cargo test --all-targets"],
            lint_commands=["cargo clippy --all-targets -- -D warnings"],
            languages=["Rust"],
        ),
        repo_map=SimpleNamespace(
            entrypoints=["src/main.rs"],
            manifests=["Cargo.toml"],
            source_files=[
                "src/pack.rs",
                "src/mascot/bird.rs",
                "src/animation.rs",
            ],
            test_files=["tests/bird_pack.rs", "tests/approved_roster.rs"],
            asset_files=["assets/bird/strip.png", "catalog_icons/bird.png"],
            docs_paths=["AGENT_PET_GUIDE.md", "animal_prompts_guide.md"],
            directories=[
                SimpleNamespace(path=".", file_count=20, sample_files=["README.md", "Cargo.toml"])
            ],
            total_files=431,
        ),
        vulnerabilities=[],
    )
    qualification = SimpleNamespace(
        readiness_tier="ready",
        score=92,
        competing_prs=[],
        signals=[],
        warnings=[],
    )

    plan = _build_deterministic_plan(
        title="Add a bird mascot sprite pack",
        description="Add duck and goose mascot sprites and a pack loader regression test.",
        context=context,
        qualification=qualification,
        allowed_paths=[],
        budget=ExecutionBudget(),
    )

    assert "assets/bird/strip.png" in plan.files_likely_to_change
    assert "src/mascot/bird.rs" in plan.files_likely_to_change
    assert plan.tests_to_add_or_modify == ["tests/bird_pack.rs", "tests/approved_roster.rs"]
    assert "cargo test --all-targets" in plan.validation_commands
