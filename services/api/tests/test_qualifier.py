import httpx
from fastapi.testclient import TestClient

from tests.conftest import FakeGitHub


def test_qualify_ready_issue_with_no_competing_prs(
    client: TestClient,
    fake_github: FakeGitHub,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/tiangolo/fastapi":
            return httpx.Response(
                200,
                json={
                    "archived": False,
                    "disabled": False,
                    "pushed_at": "2099-01-01T00:00:00Z",
                    "license": {"spdx_id": "MIT"},
                },
            )
        if path == "/repos/tiangolo/fastapi/community/profile":
            return httpx.Response(200, json={"files": {"contributing": {"url": "https://..."}}})
        if path == "/repos/tiangolo/fastapi/issues/42":
            return httpx.Response(
                200,
                json={"state": "open", "locked": False, "assignees": [], "comments": 2},
            )
        if path == "/search/issues":
            return httpx.Response(200, json={"total_count": 0, "items": []})
        return httpx.Response(404)

    fake_github.handler = handler
    response = client.get(
        "/api/v1/github/qualify",
        params={"github_url": "https://github.com/tiangolo/fastapi/issues/42"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["readiness_tier"] == "ready"
    assert body["score"] == 100
    assert body["issue_number"] == 42
    assert body["competing_prs"] == []
    assert all(sig["status"] == "pass" for sig in body["signals"])


def test_qualify_detects_competing_prs_and_archived_repos(
    client: TestClient,
    fake_github: FakeGitHub,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/org/busy":
            return httpx.Response(
                200,
                json={
                    "archived": False,
                    "pushed_at": "2099-01-01T00:00:00Z",
                    "license": {"spdx_id": "Apache-2.0"},
                },
            )
        if path == "/repos/org/busy/community/profile":
            return httpx.Response(404)
        if path == "/repos/org/busy/issues/7":
            return httpx.Response(
                200,
                json={"state": "open", "locked": False, "assignees": [{"login": "alice"}]},
            )
        if path == "/search/issues":
            return httpx.Response(
                200,
                json={
                    "total_count": 1,
                    "items": [
                        {
                            "number": 99,
                            "title": "Fix #7",
                            "html_url": "https://github.com/org/busy/pull/99",
                        }
                    ],
                },
            )
        if path == "/repos/org/old":
            return httpx.Response(
                200,
                json={"archived": True, "pushed_at": "2020-01-01T00:00:00Z", "license": None},
            )
        if path == "/repos/org/old/community/profile":
            return httpx.Response(404)
        return httpx.Response(404)

    fake_github.handler = handler
    caution_res = client.get(
        "/api/v1/github/qualify",
        params={"github_url": "https://github.com/org/busy/issues/7"},
    )
    assert caution_res.status_code == 200
    caution_body = caution_res.json()
    assert caution_body["readiness_tier"] == "caution"
    assert len(caution_body["competing_prs"]) == 1
    assert caution_body["competing_prs"][0]["number"] == 99

    avoid_res = client.get(
        "/api/v1/github/qualify",
        params={"github_url": "https://github.com/org/old"},
    )
    assert avoid_res.status_code == 200
    assert avoid_res.json()["readiness_tier"] == "avoid"


def test_qualify_rejects_non_github_urls_and_handles_404_and_429(
    client: TestClient,
    fake_github: FakeGitHub,
) -> None:
    bad = client.get("/api/v1/github/qualify", params={"github_url": "http://169.254.169.254/foo"})
    assert bad.status_code == 422

    fake_github.handler = lambda req: httpx.Response(404, json={"message": "Not Found"})
    not_found = client.get(
        "/api/v1/github/qualify",
        params={"github_url": "https://github.com/missing/repo"},
    )
    assert not_found.status_code == 404

    fake_github.handler = lambda req: httpx.Response(
        429, headers={"Retry-After": "12"}, json={"message": "rate limit"}
    )
    limited = client.get(
        "/api/v1/github/qualify",
        params={"github_url": "https://github.com/tiangolo/fastapi"},
    )
    assert limited.status_code == 429
    assert limited.headers.get("retry-after") == "12"
