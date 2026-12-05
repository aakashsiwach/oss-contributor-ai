"""Regression tests for bounded workflow self-healing diagnostics."""

from app.contribution_workflow_runner import _build_validation_repair_context


def test_repair_context_includes_only_failed_check_diagnostics() -> None:
    context = _build_validation_repair_context(
        {
            "overall_status": "failed",
            "checks": [
                {
                    "command": "pytest -q",
                    "category": "test",
                    "status": "failed",
                    "exit_code": 1,
                    "output_excerpt": "AssertionError: expected 2, got 1",
                },
                {
                    "command": "ruff check .",
                    "category": "lint",
                    "status": "passed",
                    "exit_code": 0,
                },
            ],
            "blocking_issues": ["One assertion failed"],
        }
    )

    assert context is not None
    assert "pytest -q" in context
    assert "AssertionError" in context
    assert "ruff check ." not in context
    assert "Do not weaken, remove, skip, or rewrite tests" in context


def test_repair_context_fails_closed_for_secret_and_scope_findings() -> None:
    base = {"overall_status": "failed", "checks": [{"status": "failed"}]}

    assert (
        _build_validation_repair_context({**base, "secret_findings": [{"file_path": ".env"}]})
        is None
    )
    assert (
        _build_validation_repair_context({**base, "scope_findings": ["outside approved paths"]})
        is None
    )


def test_repair_context_is_not_created_for_passed_or_incomplete_validation() -> None:
    assert _build_validation_repair_context({"overall_status": "passed"}) is None
    assert _build_validation_repair_context({"overall_status": "incomplete"}) is None


def test_repair_context_is_bounded() -> None:
    context = _build_validation_repair_context(
        {
            "overall_status": "failed",
            "checks": [
                {
                    "status": "error",
                    "command": "pytest",
                    "output_excerpt": "x" * 10000,
                }
            ],
        }
    )

    assert context is not None
    assert len(context) <= 6000
