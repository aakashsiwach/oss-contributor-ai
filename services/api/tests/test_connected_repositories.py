"""Connected-repository listing for GitHub App user tokens vs OAuth App tokens.

Regression for the 2026-12-05 live review: ``/user/repos`` with a GitHub App
user-to-server token (``ghu_``) only returns repositories where the App is installed,
so a user without an installation saw an unexplained empty list.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.routes import connected_github
from tests.test_auth import FakeGitHubOAuth, build_client, github, sign_in  # noqa: F401

URL = "/api/v1/github/connected/repositories"


def _repo(repo_id: int, name: str, updated: str, *, private: bool = False) -> dict[str, Any]:
    return {
        "id": repo_id,
        "name": name,
        "full_name": f"octocat/{name}",
        "owner": {"login": "octocat"},
        "html_url": f"https://github.com/octocat/{name}",
        "private": private,
        "updated_at": updated,
    }


def _fake_github(
    monkeypatch: pytest.MonkeyPatch, token: str, routes: dict[str, Any]
) -> list[tuple[str, dict[str, Any] | None]]:
    calls: list[tuple[str, dict[str, Any] | None]] = []
    monkeypatch.setattr(connected_github, "_access_token", lambda request, user, session: token)

    def fake_request(request, token, method, path, *, params=None, body=None):  # type: ignore[no-untyped-def]
        calls.append((path, params))
        if path not in routes:
            raise AssertionError(f"unexpected GitHub call {path}")
        return routes[path]

    monkeypatch.setattr(connected_github, "_github_request", fake_request)
    return calls


def test_app_token_without_installation_reports_reason_and_install_url(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_client(github_app_slug="oss-contributor-ai")
    sign_in(client, github)
    calls = _fake_github(
        monkeypatch, "ghu_user_token", {"/user/installations": {"installations": []}}
    )

    res = client.get(URL, params={"per_page": 100, "visibility": "all"})

    assert res.status_code == 200
    body = res.json()
    assert body["items"] == []
    assert body["reason"] == "app_not_installed"
    assert body["install_url"] == "https://github.com/apps/oss-contributor-ai/installations/new"
    assert [path for path, _ in calls] == ["/user/installations"]


def test_app_token_without_slug_returns_null_install_url(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_client()
    sign_in(client, github)
    _fake_github(monkeypatch, "ghu_user_token", {"/user/installations": {"installations": []}})

    body = client.get(URL).json()
    assert body["reason"] == "app_not_installed"
    assert body["install_url"] is None


def test_app_token_lists_installation_repositories_with_filters_and_paging(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_client()
    sign_in(client, github)
    _fake_github(
        monkeypatch,
        "ghu_user_token",
        {
            "/user/installations": {"installations": [{"id": 11}, {"id": 22}]},
            "/user/installations/11/repositories": {
                "total_count": 2,
                "repositories": [
                    _repo(1, "old", "2026-01-01T00:00:00Z"),
                    _repo(2, "secret", "2026-06-01T00:00:00Z", private=True),
                ],
            },
            # Repository 1 is visible through both installations; it must not duplicate.
            "/user/installations/22/repositories": {
                "total_count": 2,
                "repositories": [
                    _repo(1, "old", "2026-01-01T00:00:00Z"),
                    _repo(3, "new", "2026-12-01T00:00:00Z"),
                ],
            },
        },
    )

    body = client.get(URL, params={"per_page": 100}).json()
    assert [item["name"] for item in body["items"]] == ["new", "secret", "old"]
    assert body["total_count"] == 3
    assert "reason" not in body

    public = client.get(URL, params={"visibility": "public"}).json()
    assert [item["name"] for item in public["items"]] == ["new", "old"]

    second_page = client.get(URL, params={"per_page": 2, "page": 2}).json()
    assert [item["name"] for item in second_page["items"]] == ["old"]


def test_app_installed_with_no_granted_repositories_points_to_installation_settings(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_client()
    sign_in(client, github)
    _fake_github(
        monkeypatch,
        "ghu_user_token",
        {
            "/user/installations": {
                "installations": [
                    {"id": 11, "html_url": "https://github.com/settings/installations/11"}
                ]
            },
            "/user/installations/11/repositories": {"total_count": 0, "repositories": []},
        },
    )

    body = client.get(URL).json()
    assert body["items"] == []
    assert body["reason"] == "no_repositories_granted"
    assert body["install_url"] == "https://github.com/settings/installations/11"


def test_app_token_owner_affiliation_excludes_organization_repositories(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_client()
    sign_in(client, github)
    calls = _fake_github(
        monkeypatch,
        "ghu_user_token",
        {
            "/user": {"login": "octocat"},
            "/user/installations": {"installations": [{"id": 11}]},
            "/user/installations/11/repositories": {
                "total_count": 2,
                "repositories": [
                    _repo(1, "personal", "2026-12-01T00:00:00Z"),
                    {
                        **_repo(2, "organization-project", "2026-12-02T00:00:00Z"),
                        "owner": {"login": "octo-org"},
                        "full_name": "octo-org/organization-project",
                    },
                ],
            },
        },
    )

    response = client.get(URL, params={"affiliation": "owner", "per_page": 100})

    assert response.status_code == 200
    body = response.json()
    assert [item["full_name"] for item in body["items"]] == ["octocat/personal"]
    assert body["total_count"] == 1
    assert [path for path, _ in calls] == [
        "/user",
        "/user/installations",
        "/user/installations/11/repositories",
    ]


def test_oauth_app_token_keeps_user_repos_listing(
    build_client: Callable[..., TestClient],  # noqa: F811
    github: FakeGitHubOAuth,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = build_client()
    sign_in(client, github)
    calls = _fake_github(
        monkeypatch, "gho_oauth_token", {"/user/repos": [_repo(7, "tool", "2026-12-01T00:00:00Z")]}
    )

    body = client.get(URL, params={"per_page": 100}).json()
    assert [item["full_name"] for item in body["items"]] == ["octocat/tool"]
    assert "reason" not in body
    assert calls[0][0] == "/user/repos"
    assert calls[0][1]["per_page"] == 100
