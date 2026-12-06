import asyncio
import logging
import time
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient

from app.github_client import GitHubClient
from app.main import app, create_app
from app.routes.github import get_github_client


def _make_test_client(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    token: str | None = None,
) -> TestClient:
    transport = httpx.MockTransport(handler)
    async_client = httpx.AsyncClient(transport=transport)
    github_client = GitHubClient(http_client=async_client, token=token)
    app.dependency_overrides[get_github_client] = lambda: github_client
    return TestClient(app)


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


def test_repository_search_success_normalizes_payload() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["params"] = dict(request.url.params)
        captured["user_agent"] = request.headers.get("User-Agent")
        captured["api_version"] = request.headers.get("X-GitHub-Api-Version")
        return httpx.Response(
            200,
            json={
                "total_count": 1,
                "incomplete_results": False,
                "items": [
                    {
                        "id": 101,
                        "full_name": "tiangolo/fastapi",
                        "description": "FastAPI framework",
                        "html_url": "https://github.com/tiangolo/fastapi",
                        "language": "Python",
                        "stargazers_count": 80000,
                        "open_issues_count": 42,
                        "updated_at": "2026-12-01T10:00:00Z",
                    }
                ],
            },
        )

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/repositories?q=%20%20fastapi%20%20")

    assert response.status_code == 200
    assert captured["path"] == "/search/repositories"
    assert captured["params"] == {
        "q": "fastapi",
        "sort": "updated",
        "order": "desc",
        "per_page": "10",
        "page": "1",
    }
    assert captured["user_agent"] == "oss-contributor-ai-api/0.1.0"
    assert captured["api_version"] == "2022-11-28"
    assert response.json() == {
        "total_count": 1,
        "page": 1,
        "per_page": 10,
        "incomplete_results": False,
        "items": [
            {
                "id": 101,
                "full_name": "tiangolo/fastapi",
                "description": "FastAPI framework",
                "html_url": "https://github.com/tiangolo/fastapi",
                "language": "Python",
                "stargazers_count": 80000,
                "open_issues_count": 42,
                "updated_at": "2026-12-01T10:00:00Z",
            }
        ],
    }


def test_repository_search_supports_pagination_and_sorting() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return httpx.Response(200, json={"total_count": 0, "items": []})

    client = _make_test_client(handler)
    response = client.get(
        "/api/v1/github/repositories?q=python&per_page=5&page=3&sort=stars&order=asc"
    )

    assert response.status_code == 200
    assert captured_params == {
        "q": "python",
        "sort": "stars",
        "order": "asc",
        "per_page": "5",
        "page": "3",
    }
    assert response.json() == {
        "total_count": 0,
        "page": 3,
        "per_page": 5,
        "incomplete_results": False,
        "items": [],
    }


def test_issue_search_success_qualifies_and_normalizes_labels() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "total_count": 1,
                "incomplete_results": False,
                "items": [
                    {
                        "id": 5001,
                        "number": 12,
                        "title": "Improve API error handling",
                        "html_url": "https://github.com/example/repo/issues/12",
                        "state": "open",
                        "repository_url": "https://api.github.com/repos/example/repo",
                        "labels": [
                            {"name": "good first issue"},
                            "help wanted",
                            {"color": "ffffff"},
                        ],
                        "comments": 3,
                        "updated_at": "2026-12-01T09:00:00Z",
                    }
                ],
            },
        )

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/issues?q=good%20first%20issue")

    assert response.status_code == 200
    assert captured_params["q"] == "good first issue is:issue is:open"
    assert response.json() == {
        "total_count": 1,
        "page": 1,
        "per_page": 10,
        "incomplete_results": False,
        "items": [
            {
                "id": 5001,
                "number": 12,
                "title": "Improve API error handling",
                "html_url": "https://github.com/example/repo/issues/12",
                "state": "open",
                "repository_url": "https://api.github.com/repos/example/repo",
                "labels": ["good first issue", "help wanted"],
                "comments": 3,
                "updated_at": "2026-12-01T09:00:00Z",
            }
        ],
    }


def test_issue_search_avoids_duplicate_qualifiers() -> None:
    captured_params: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.update(dict(request.url.params))
        return httpx.Response(200, json={"total_count": 0, "items": []})

    client = _make_test_client(handler)
    response = client.get(
        "/api/v1/github/issues?q=label%3Abug%20is%3Aissue%20is%3Aopen&sort=comments&order=asc"
    )

    assert response.status_code == 200
    assert captured_params["q"] == "label:bug is:issue is:open"
    assert captured_params["sort"] == "comments"
    assert captured_params["order"] == "asc"
    assert response.json()["items"] == []


@pytest.mark.parametrize(
    "endpoint",
    ["/api/v1/github/repositories", "/api/v1/github/issues"],
)
@pytest.mark.parametrize(
    "query_string",
    [
        "",
        "q=x",
        "q=%20%20%20",
        "q=%20a%20",
        f"q={'a' * 201}",
        "q=python%0Afast",
    ],
)
def test_search_rejects_invalid_queries(endpoint: str, query_string: str) -> None:
    client = TestClient(app)
    url = f"{endpoint}?{query_string}" if query_string else endpoint
    response = client.get(url)
    assert response.status_code == 422


def test_repository_search_rejects_short_query() -> None:
    client = TestClient(app)
    response = client.get("/api/v1/github/repositories?q=x")
    assert response.status_code == 422


def test_issue_search_rejects_invalid_page_size() -> None:
    client = TestClient(app)
    response = client.get("/api/v1/github/issues?q=good%20first%20issue&per_page=100")
    assert response.status_code == 422


@pytest.mark.parametrize(
    "query_string",
    [
        "q=python&per_page=0",
        "q=python&per_page=31",
        "q=python&page=0",
        "q=python&page=101",
        "q=python&page=35&per_page=30",
        "q=python&sort=invalid",
        "q=python&order=sideways",
    ],
)
def test_search_rejects_invalid_pagination_and_sorting(query_string: str) -> None:
    client = TestClient(app)
    response = client.get(f"/api/v1/github/repositories?{query_string}")
    assert response.status_code == 422


def test_rate_limit_429_forwards_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "45"},
            json={"message": "API rate limit exceeded"},
        )

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/repositories?q=python")

    assert response.status_code == 429
    assert response.headers.get("retry-after") == "45"
    assert "rate limit" in response.json()["detail"].lower()


def test_rate_limit_403_with_zero_remaining_returns_429() -> None:
    reset_at = int(time.time()) + 30

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            headers={
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Reset": str(reset_at),
            },
            json={"message": "API rate limit exceeded for IP."},
        )

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/issues?q=good%20first%20issue")

    assert response.status_code == 429
    assert int(response.headers["retry-after"]) >= 1
    assert "rate limit" in response.json()["detail"].lower()


def test_upstream_401_never_leaks_github_token(caplog: pytest.LogCaptureFixture) -> None:
    secret_token = "ghp_super_secret_do_not_leak_12345"
    seen_auth: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth["header"] = request.headers.get("Authorization")
        return httpx.Response(401, json={"message": "Bad credentials"})

    client = _make_test_client(handler, token=secret_token)
    with caplog.at_level(logging.WARNING):
        response = client.get("/api/v1/github/repositories?q=python")

    assert seen_auth["header"] == f"Bearer {secret_token}"
    assert response.status_code == 502
    assert secret_token not in response.text
    assert secret_token not in caplog.text
    assert response.json() == {"detail": "GitHub API authentication failed on the server."}


def test_upstream_422_surfaces_safe_validation_detail() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={
                "message": "Validation Failed",
                "errors": [{"message": "The search query contains an invalid qualifier."}],
            },
        )

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/repositories?q=bad%3Aqualifier")

    assert response.status_code == 422
    assert (
        response.json()["detail"]
        == "Invalid GitHub search query: The search query contains an invalid qualifier."
    )


def test_upstream_503_returns_502() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="Service Unavailable")

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/repositories?q=python")

    assert response.status_code == 502
    assert response.json() == {"detail": "GitHub API request failed with status 503."}


def test_upstream_timeout_returns_504() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/issues?q=good%20first%20issue")

    assert response.status_code == 504
    assert response.json() == {"detail": "GitHub API request timed out. Please try again."}


def test_upstream_connect_error_returns_502() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _make_test_client(handler)
    response = client.get("/api/v1/github/repositories?q=python")

    assert response.status_code == 502
    assert response.json() == {"detail": "Unable to reach GitHub API."}


def test_malformed_json_and_incomplete_item_return_502() -> None:
    def bad_json_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    client = _make_test_client(bad_json_handler)
    response = client.get("/api/v1/github/repositories?q=python")
    assert response.status_code == 502
    assert response.json() == {"detail": "GitHub API returned invalid JSON."}

    def incomplete_item_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"total_count": 1, "items": [{"id": 1}]})

    client = _make_test_client(incomplete_item_handler)
    response = client.get("/api/v1/github/repositories?q=python")
    assert response.status_code == 502
    assert response.json() == {"detail": "GitHub API returned an incomplete repository record."}


def test_cors_and_lifespan_behavior() -> None:
    with TestClient(create_app()) as test_client:
        health_response = test_client.get(
            "/health",
            headers={"Origin": "http://localhost:3000"},
        )
        assert health_response.status_code == 200
        assert health_response.headers.get("access-control-allow-origin") == "http://localhost:3000"

        blocked_response = test_client.get(
            "/health",
            headers={"Origin": "https://evil.example.com"},
        )
        assert blocked_response.status_code == 200
        assert blocked_response.headers.get("access-control-allow-origin") is None


def _pull(number: int, ref: str, owner: str) -> dict[str, object]:
    return {
        "number": number,
        "state": "open",
        "draft": True,
        "head": {"ref": ref, "user": {"login": owner}, "repo": {"full_name": f"{owner}/project"}},
    }


def test_find_pull_request_by_head_accepts_only_the_exact_fork_branch() -> None:
    branch = "oss-ai/task-1234"
    listed = [
        _pull(40, branch, "someone-else"),
        _pull(41, f"{branch}-recovery-1", "contributor"),
        _pull(42, branch, "Contributor"),
    ]
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/repos/upstream/project/pulls":
            assert request.url.params["head"] == f"contributor:{branch}"
            assert request.url.params["state"] == "all"
            return httpx.Response(200, json=listed)
        if request.url.path == "/repos/upstream/project/pulls/42":
            return httpx.Response(200, json=listed[-1])
        return httpx.Response(404, json={"message": "not found"})

    github = GitHubClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    find = github.find_pull_request_by_head

    result = asyncio.run(find("upstream", "project", f"contributor:{branch}"))
    assert result is not None
    assert result["number"] == 42
    assert [request.url.path for request in requests] == [
        "/repos/upstream/project/pulls",
        "/repos/upstream/project/pulls/42",
    ]

    listed.pop()
    assert asyncio.run(find("upstream", "project", f"contributor:{branch}")) is None


def test_branch_exists_probes_the_exact_git_ref() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/me/project/git/ref/heads/oss-ai/present":
            return httpx.Response(200, json={"ref": "refs/heads/oss-ai/present"})
        if "/commits/" in request.url.path:
            return httpx.Response(422, json={"message": "No commit found for SHA"})
        return httpx.Response(404, json={"message": "Not Found"})

    github = GitHubClient(http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert asyncio.run(github.branch_exists("me", "project", "oss-ai/present")) is True
    assert asyncio.run(github.branch_exists("me", "project", "oss-ai/missing")) is False
