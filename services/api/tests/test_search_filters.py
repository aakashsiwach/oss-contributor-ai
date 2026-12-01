from datetime import date
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.github_client import GitHubClient
from app.main import app
from app.routes.github import get_github_client
from app.search_filters import build_issue_query, build_repository_query, validate_labels

EMPTY_SEARCH = {"total_count": 0, "incomplete_results": False, "items": []}


@pytest.fixture
def captured_query() -> Any:
    """Route GitHub calls to a fake that records the forwarded ``q`` parameter."""
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["q"] = request.url.params["q"]
        return httpx.Response(200, json=EMPTY_SEARCH)

    github = GitHubClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    app.dependency_overrides[get_github_client] = lambda: github
    yield captured, TestClient(app)
    app.dependency_overrides.clear()


# --- Pure query builders --------------------------------------------------------------


def test_repository_query_without_filters_is_unchanged() -> None:
    assert build_repository_query("fastapi") == "fastapi"


def test_repository_query_with_all_filters() -> None:
    query = build_repository_query(
        "web framework",
        language="Jupyter Notebook",
        topic="machine-learning",
        min_stars=100,
        pushed_after=date(2026, 6, 1),
        exclude_archived=True,
    )
    assert query == (
        'web framework language:"Jupyter Notebook" topic:machine-learning '
        "stars:>=100 pushed:>=2026-06-01 archived:false"
    )


def test_issue_query_without_filters_is_unchanged() -> None:
    assert build_issue_query("crash") == "crash"


def test_issue_query_with_all_filters() -> None:
    query = build_issue_query(
        "crash",
        language="python",
        labels=["good first issue", "bug"],
        repository="pallets/flask",
        no_assignee=True,
        updated_after=date(2026, 11, 1),
    )
    assert query == (
        'crash language:python label:"good first issue" label:bug '
        "repo:pallets/flask no:assignee updated:>=2026-11-01"
    )


def test_min_stars_zero_is_applied() -> None:
    assert build_repository_query("x y", min_stars=0) == "x y stars:>=0"


def test_validate_labels_trims_and_dedupes() -> None:
    assert validate_labels([" bug ", "bug", "help wanted"]) == ["bug", "help wanted"]
    assert validate_labels(None) is None


@pytest.mark.parametrize(
    "labels",
    [
        [""],
        ['say "hi"'],
        ["back\\slash"],
        ["new\nline"],
        ["x" * 51],
        ["a", "b", "c", "d", "e", "f"],
    ],
)
def test_validate_labels_rejects_unsafe_values(labels: list[str]) -> None:
    with pytest.raises(ValueError):
        validate_labels(labels)


# --- Routes ---------------------------------------------------------------------------


def test_repository_route_forwards_filters(captured_query: Any) -> None:
    captured, client = captured_query
    response = client.get(
        "/api/v1/github/repositories",
        params={
            "q": "fastapi",
            "language": "python",
            "topic": "web",
            "min_stars": 50,
            "pushed_after": "2026-01-15",
            "exclude_archived": "true",
        },
    )

    assert response.status_code == 200
    assert captured["q"] == (
        "fastapi language:python topic:web stars:>=50 pushed:>=2026-01-15 archived:false"
    )


def test_repository_route_without_filters_forwards_query_verbatim(captured_query: Any) -> None:
    captured, client = captured_query
    response = client.get("/api/v1/github/repositories", params={"q": "language:go stars:>10"})

    assert response.status_code == 200
    assert captured["q"] == "language:go stars:>10"


def test_issue_route_forwards_repeated_labels_and_filters(captured_query: Any) -> None:
    captured, client = captured_query
    response = client.get(
        "/api/v1/github/issues",
        params=[
            ("q", "crash"),
            ("label", "good first issue"),
            ("label", "bug"),
            ("language", "rust"),
            ("repo", "rust-lang/rust"),
            ("no_assignee", "true"),
            ("updated_after", "2026-11-01"),
        ],
    )

    assert response.status_code == 200
    assert captured["q"] == (
        'crash language:rust label:"good first issue" label:bug repo:rust-lang/rust '
        "no:assignee updated:>=2026-11-01 is:issue is:open"
    )


@pytest.mark.parametrize(
    "params",
    [
        {"topic": "Machine Learning"},
        {"topic": "-bad"},
        {"language": "py thon:evil"},
        {"language": 'c"pp'},
        {"language": "x" * 51},
        {"min_stars": -1},
        {"min_stars": "lots"},
        {"pushed_after": "yesterday"},
        {"exclude_archived": "maybe"},
    ],
)
def test_repository_route_rejects_invalid_filters(
    captured_query: Any, params: dict[str, Any]
) -> None:
    captured, client = captured_query
    response = client.get("/api/v1/github/repositories", params={"q": "fastapi", **params})

    assert response.status_code == 422
    assert "q" not in captured


@pytest.mark.parametrize(
    "params",
    [
        [("label", 'a"b')],
        [("label", "")],
        [("label", str(index)) for index in range(6)],
        [("repo", "not-a-repo")],
        [("repo", "owner/repo extra")],
        [("updated_after", "2026-13-01")],
        [("no_assignee", "perhaps")],
    ],
)
def test_issue_route_rejects_invalid_filters(
    captured_query: Any, params: list[tuple[str, str]]
) -> None:
    captured, client = captured_query
    response = client.get("/api/v1/github/issues", params=[("q", "crash"), *params])

    assert response.status_code == 422
    assert "q" not in captured
