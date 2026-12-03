import json

import pytest

from app.task_planner import PlannerConfigError, _bound_prompt_context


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
