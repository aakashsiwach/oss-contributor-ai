import json

import pytest

from app.task_planner import (
    PlannerConfigError,
    _bound_prompt_context,
    _fallback_repository_files,
    rank_repository_files,
)


def test_prompt_context_is_trimmed_to_agent_budget() -> None:
    payload = {
        "repo_map": {
            "default_branch": "main",
            "total_files": 5000,
            "truncated": True,
            "directories": [
                {
                    "path": f"src/module-{index}",
                    "file_count": 50,
                    "sample_files": [f"f-{n}.py" for n in range(20)],
                }
                for index in range(40)
            ],
            "entrypoints": [f"src/main-{index}.py" for index in range(100)],
            "manifests": [f"manifest-{index}.json" for index in range(100)],
        },
        "untrusted_issue_data": {
            "title": "Fix empty input",
            "description": "Issue details " * 1000,
            "project_docs": [
                {
                    "path": f"docs/{index}.md",
                    "excerpt": "project context " * 1000,
                    "untrusted": True,
                }
                for index in range(5)
            ],
        },
    }

    bounded = _bound_prompt_context(payload, max_context_tokens=1024)

    assert len(json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))) <= 1024 * 4
    assert len(bounded["repo_map"]["directories"]) < 40
    assert bounded["untrusted_issue_data"]["description"]


def test_prompt_context_rejects_budget_too_small_for_minimum_context() -> None:
    payload = {
        "repo_map": {
            "default_branch": "main",
            "total_files": 1,
            "truncated": False,
            "directories": [],
            "entrypoints": [],
            "manifests": [],
        },
        "untrusted_issue_data": {"title": "Fix", "description": "Issue", "project_docs": []},
    }

    with pytest.raises(PlannerConfigError):
        _bound_prompt_context(payload, max_context_tokens=1)


def test_repository_file_ranking_uses_issue_terms_and_respects_allowed_paths() -> None:
    ranked = rank_repository_files(
        [
            "src/auth/session_manager.py",
            "src/payments/refund_handler.py",
            "tests/test_refund_handler.py",
            "docs/refunds.md",
        ],
        issue_text="Refund handler should reject duplicate refund requests",
        allowed_paths=["src", "tests"],
        limit=3,
    )

    assert ranked == [
        "src/payments/refund_handler.py",
        "tests/test_refund_handler.py",
    ]

    assert (
        rank_repository_files(
            ["src/auth/session_manager.py"],
            issue_text="Refund handler should reject duplicate refund requests",
        )
        == []
    )



def test_deterministic_file_fallback_uses_only_inspected_source_files() -> None:
    inspected_paths = [
        "README.md",
        "package.json",
        "src/index.ts",
        "src/generated.lock",
        ".github/workflows/ci.yml",
        "docs/contributing.md",
    ]

    assert _fallback_repository_files(inspected_paths, allowed_paths=[]) == ["src/index.ts"]
    assert (
        _fallback_repository_files(
            inspected_paths,
            allowed_paths=["docs"],
        )
        == []
    )
    assert (
        _fallback_repository_files(
            [*inspected_paths, "src/format.ts", "tests/parser.test.ts"],
            allowed_paths=["src"],
            limit=2,
        )
        == ["src/index.ts", "src/format.ts"]
    )
