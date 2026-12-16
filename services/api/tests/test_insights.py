from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import GitHubBuildRun, RepoContext, User
from app.routes import insights


class InsightsGitHubStub:
    """In-memory GitHub REST stub for the read-only engineering insights endpoints."""

    def __init__(self) -> None:
        self.token = "gho_test_token"
        self.requests: list[tuple[str, dict[str, Any] | None]] = []

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        self.requests.append((path, params))
        if path == "/user/repos":
            return [
                {
                    "id": 1,
                    "full_name": "octocat/demo",
                    "name": "demo",
                    "owner": {"login": "octocat"},
                    "default_branch": "main",
                    "pushed_at": "2026-12-15T10:00:00Z",
                },
                {
                    "id": 2,
                    "full_name": "octo-org/shared",
                    "name": "shared",
                    "owner": {"login": "octo-org"},
                    "default_branch": "main",
                    "pushed_at": "2026-12-15T11:00:00Z",
                },
            ]
        if path == "/repos/octocat/demo/actions/runs":
            return {
                "total_count": 1,
                "workflow_runs": [
                    {
                        "id": 420,
                        "name": "CI",
                        "head_branch": "main",
                        "head_sha": "a" * 40,
                        "event": "pull_request",
                        "status": "completed",
                        "conclusion": "failure",
                        "html_url": "https://github.com/octocat/demo/actions/runs/420",
                        "run_number": 12,
                        "run_attempt": 2,
                        "created_at": "2026-12-07T10:00:00Z",
                        "updated_at": "2026-12-07T10:05:00Z",
                    }
                ],
            }
        if path == "/repos/octocat/demo/actions/runs/420/jobs":
            return {
                "jobs": [
                    {
                        "id": 721,
                        "name": "api",
                        "status": "completed",
                        "conclusion": "failure",
                        "steps": [
                            {
                                "name": "Run tests",
                                "status": "completed",
                                "conclusion": "failure",
                                "number": 3,
                            }
                        ],
                    }
                ]
            }
        if path == "/user":
            return {"login": "octocat"}
        if path == "/search/issues":
            return {
                "total_count": 1,
                "items": [
                    {
                        "id": 100,
                        "number": 9,
                        "title": "Improve API error handling",
                        "html_url": "https://github.com/octocat/demo/pull/9",
                        "state": "closed",
                        "updated_at": "2026-12-07T12:00:00Z",
                        "created_at": "2026-12-06T12:00:00Z",
                        "closed_at": "2026-12-07T12:00:00Z",
                        "repository_url": "https://api.github.com/repos/octocat/demo",
                        "comments": 2,
                        "labels": [{"name": "bug"}],
                    }
                ],
            }
        if path == "/repos/octocat/demo/pulls/9":
            return {
                "number": 9,
                "title": "Improve API error handling",
                "state": "closed",
                "draft": False,
                "merged": True,
                "html_url": "https://github.com/octocat/demo/pull/9",
                "created_at": "2026-12-06T12:00:00Z",
                "updated_at": "2026-12-07T12:00:00Z",
                "merged_at": "2026-12-07T12:00:00Z",
                "base": {"ref": "main"},
                "head": {"ref": "fix/api-errors", "sha": "b" * 40},
            }
        if path == "/repos/octocat/demo/pulls/9/reviews":
            return [
                {
                    "id": 10,
                    "state": "APPROVED",
                    "body": "Looks good.",
                    "submitted_at": "2026-12-07T11:00:00Z",
                    "user": {"login": "maintainer"},
                }
            ]
        if path == "/repos/octocat/demo/issues/9/comments":
            return [
                {
                    "id": 11,
                    "body": "Thanks for the contribution.",
                    "created_at": "2026-12-07T11:10:00Z",
                    "user": {"login": "maintainer"},
                }
            ]
        if path == "/repos/octocat/demo/pulls/9/comments":
            return [
                {
                    "id": 12,
                    "body": "Please keep this null guard.",
                    "path": "app/api.py",
                    "line": 42,
                    "original_line": 40,
                    "created_at": "2026-12-07T11:20:00Z",
                    "user": {"login": "reviewer"},
                    "html_url": "https://github.com/octocat/demo/pull/9#discussion_r12",
                    "diff_hunk": "@@ -39,2 +41,3 @@\n+    if value is None:",
                }
            ]
        if path == "/repos/octocat/demo/pulls/9/commits":
            return [
                {
                    "sha": "b" * 40,
                    "commit": {"message": "Handle null API inputs"},
                    "html_url": "https://github.com/octocat/demo/commit/" + "b" * 40,
                }
            ]
        if path == "/repos/octocat/demo/commits/" + "b" * 40 + "/check-runs":
            return {
                "check_runs": [
                    {
                        "id": 13,
                        "name": "API checks",
                        "status": "completed",
                        "conclusion": "success",
                        "completed_at": "2026-12-07T11:30:00Z",
                    }
                ]
            }
        raise AssertionError(f"Unexpected GitHub API request: {method} {path}")

    async def download_job_logs(self, owner: str, repository: str, job_id: int) -> str:
        assert (owner, repository, job_id) == ("octocat", "demo", 721)
        return "API test run output"


def _owner_id(session: Session) -> User:
    user = User(
        github_user_id=9001,
        github_login="octocat",
        avatar_url=None,
        access_status="approved",
        is_admin=False,
    )
    session.add(user)
    session.flush()
    return user


def test_engineering_insights_endpoints_return_builds_pr_activity_and_quality(
    api_client: TestClient,
    db_session: Session,
) -> None:
    user = _owner_id(db_session)
    db_session.add(
        RepoContext(
            user_id=user.id,
            repository_full_name="octocat/demo",
            github_url="https://github.com/octocat/demo",
            ref_requested="main",
            commit_sha="c" * 40,
            trust_warning="Repository content is untrusted input.",
            osv_status="checked",
            detected_stack={},
            repo_map={},
            project_docs=[],
            dependencies=[{"name": "requests", "version": "2.31.0"}],
            vulnerabilities=[
                {
                    "package": "requests",
                    "version": "2.31.0",
                    "ecosystem": "PyPI",
                    "osv_id": "GHSA-example",
                    "summary": "Example dependency advisory",
                    "severity": "MODERATE",
                    "fixed_versions": ["2.32.0"],
                    "reference_url": "https://osv.dev/vulnerability/GHSA-example",
                    "caveat": "Verify the resolved dependency in a lockfile.",
                }
            ],
            analysis_findings=[
                {
                    "rule_id": "ci.pull_request_target",
                    "category": "ci_security",
                    "severity": "high",
                    "confidence": "medium",
                    "file_path": ".github/workflows/ci.yml",
                    "line_number": 18,
                    "evidence": "pull_request_target:",
                    "remediation": "Do not execute fork code with write secrets.",
                    "confirmed": False,
                    "caveat": "Static lead requiring review.",
                },
                {
                    "rule_id": "test.cvss",
                    "category": "supply_chain",
                    "severity": "CVSS_V3: 9.8",
                    "confidence": "high",
                    "file_path": "requirements.txt",
                    "line_number": 1,
                    "evidence": "Example CVSS finding",
                    "remediation": "Upgrade to a fixed release.",
                    "confirmed": False,
                    "caveat": "Example evidence.",
                },
            ],
        )
    )
    db_session.commit()

    github = InsightsGitHubStub()
    overrides = api_client.app.dependency_overrides.copy()
    api_client.app.dependency_overrides[insights.require_user] = lambda: user
    api_client.app.dependency_overrides[insights.get_github_client] = lambda: github

    try:
        builds = api_client.get(
            "/api/v1/insights/builds",
            params={"repository": "octocat/demo", "per_page": 20},
        )
        assert builds.status_code == 200
        build = builds.json()["items"][0]
        assert build["id"] == 420
        assert build["event"] == "pull_request"
        assert build["conclusion"] == "failure"
        assert build["run_attempt"] == 2

        with db_session.no_autoflush:
            stored = (
                db_session.query(GitHubBuildRun)
                .filter_by(
                    user_id=user.id,
                    repository_full_name="octocat/demo",
                    workflow_run_id=420,
                )
                .one()
            )
        assert stored.status == "completed"

        jobs = api_client.get(
            "/api/v1/insights/builds/420/jobs",
            params={"repository": "octocat/demo"},
        )
        assert jobs.status_code == 200
        assert jobs.json()["items"][0]["steps"][0]["conclusion"] == "failure"

        logs = api_client.get(
            "/api/v1/insights/builds/420/jobs/721/logs",
            params={"repository": "octocat/demo"},
        )
        assert logs.status_code == 200
        assert logs.json()["content"] == "API test run output"
        assert "signed" not in logs.json()["content"]

        prs = api_client.get(
            "/api/v1/insights/pull-requests",
            params={"state": "all", "per_page": 30},
        )
        assert prs.status_code == 200
        assert prs.json()["items"][0]["number"] == 9

        activity = api_client.get("/api/v1/insights/pull-requests/octocat/demo/9")
        assert activity.status_code == 200
        details = activity.json()
        assert details["pull_request"]["merged"] is True
        assert details["reviews"][0]["state"] == "APPROVED"
        assert details["comments"][0]["body"] == "Thanks for the contribution."
        assert details["review_comments"][0]["path"] == "app/api.py"
        assert details["review_comments"][0]["line"] == 42
        assert details["checks"][0]["conclusion"] == "success"
        assert details["commits"][0]["message"] == "Handle null API inputs"

        quality = api_client.get("/api/v1/insights/quality")
        assert quality.status_code == 200
        summary = quality.json()
        assert summary["repositories_scanned"] == 1
        assert summary["dependencies_observed"] == 1
        assert summary["findings_count"] == 3
        assert summary["severity"] == {
            "critical": 1,
            "high": 1,
            "medium": 1,
            "low": 0,
            "unknown": 0,
        }
        assert any(
            item.get("file_path") == ".github/workflows/ci.yml"
            and item.get("evidence") == "pull_request_target:"
            for item in summary["findings"]
        )
    finally:
        api_client.app.dependency_overrides.clear()
        api_client.app.dependency_overrides.update(overrides)


def test_owned_repository_ci_scan_only_scans_personal_repositories_and_persists_runs(
    api_client: TestClient,
    db_session: Session,
) -> None:
    user = _owner_id(db_session)
    # The endpoint uses a separate request-scoped session and writes CI snapshots.
    # Commit the fixture user first so SQLite does not hold a competing write lock.
    db_session.commit()
    github = InsightsGitHubStub()
    overrides = api_client.app.dependency_overrides.copy()
    api_client.app.dependency_overrides[insights.require_user] = lambda: user
    api_client.app.dependency_overrides[insights.get_github_client] = lambda: github
    try:
        response = api_client.get(
            "/api/v1/insights/owned-repositories/ci-health/scan",
            params={"per_repository": 5},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["account"] == "octocat"
        assert body["repositories_scanned"] == 1
        assert body["counts"]["failing"] == 1
        assert body["counts"]["healthy"] == 0
        assert body["items"][0]["repository"] == "octocat/demo"
        assert body["items"][0]["default_branch"] == "main"
        assert body["items"][0]["latest_run"]["id"] == 420
        assert not any(
            path.endswith("/octo-org/shared/actions/runs") for path, _ in github.requests
        )
        stored = (
            db_session.query(GitHubBuildRun)
            .filter_by(
                user_id=user.id,
                repository_full_name="octocat/demo",
                workflow_run_id=420,
            )
            .one()
        )
        assert stored.conclusion == "failure"
    finally:
        api_client.app.dependency_overrides.clear()
        api_client.app.dependency_overrides.update(overrides)


def test_owned_repository_ci_scan_filters_github_app_installations_by_personal_owner(
    api_client: TestClient,
    db_session: Session,
) -> None:
    user = _owner_id(db_session)
    # Release the fixture session's SQLite write lock before the API persists runs.
    db_session.commit()

    class AppTokenStub(InsightsGitHubStub):
        def __init__(self) -> None:
            super().__init__()
            self.token = "ghu_app_token"

        async def _request_json(
            self,
            method: str,
            path: str,
            *,
            params: dict[str, Any] | None = None,
        ) -> Any:
            self.requests.append((path, params))
            if path == "/user":
                return {"login": "octocat"}
            if path == "/user/installations":
                return {"installations": [{"id": 44}]}
            if path == "/user/installations/44/repositories":
                return {
                    "total_count": 2,
                    "repositories": [
                        {
                            "id": 1,
                            "full_name": "octocat/personal",
                            "owner": {"login": "octocat"},
                            "default_branch": "main",
                        },
                        {
                            "id": 2,
                            "full_name": "octo-org/shared",
                            "owner": {"login": "octo-org"},
                            "default_branch": "main",
                        },
                    ],
                }
            if path == "/repos/octocat/personal/actions/runs":
                return {
                    "total_count": 1,
                    "workflow_runs": [
                        {
                            "id": 501,
                            "name": "CI",
                            "head_branch": "main",
                            "head_sha": "d" * 40,
                            "status": "completed",
                            "conclusion": "success",
                            "html_url": "https://github.com/octocat/personal/actions/runs/501",
                            "created_at": "2026-12-15T10:00:00Z",
                            "updated_at": "2026-12-15T10:05:00Z",
                        }
                    ],
                }
            raise AssertionError(f"Unexpected GitHub API request: {method} {path}")

    github = AppTokenStub()
    overrides = api_client.app.dependency_overrides.copy()
    api_client.app.dependency_overrides[insights.require_user] = lambda: user
    api_client.app.dependency_overrides[insights.get_github_client] = lambda: github
    try:
        response = api_client.get("/api/v1/insights/owned-repositories/ci-health/scan")
        assert response.status_code == 200
        body = response.json()
        assert body["repositories_scanned"] == 1
        assert body["counts"]["healthy"] == 1
        assert body["items"][0]["repository"] == "octocat/personal"
        assert not any("octo-org/shared" in path for path, _ in github.requests)
    finally:
        api_client.app.dependency_overrides.clear()
        api_client.app.dependency_overrides.update(overrides)


def test_engineering_insights_require_sign_in_even_when_legacy_routes_are_public(
    api_client: TestClient,
) -> None:
    previous_overrides = api_client.app.dependency_overrides.copy()
    api_client.app.dependency_overrides.pop(insights.require_user, None)
    try:
        response = api_client.get("/api/v1/insights/quality")
        assert response.status_code == 401
        assert response.json()["detail"] == "Authentication required."
    finally:
        api_client.app.dependency_overrides.clear()
        api_client.app.dependency_overrides.update(previous_overrides)
