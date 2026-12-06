from datetime import UTC, datetime

import pytest

from app.discovery_engine import DiscoveryScanRequest, run_discovery_scan
from app.github_client import GitHubUpstreamError
from app.schemas import (
    IssueItem,
    IssueSearchResponse,
    QualificationResponse,
    QualificationSignal,
)


class FakeGitHubClient:
    async def search_issues(self, query, **kwargs):
        self.query = query
        self.kwargs = kwargs
        return IssueSearchResponse(
            total_count=1,
            page=1,
            per_page=kwargs["per_page"],
            items=[
                IssueItem(
                    id=123,
                    number=7,
                    title="Fix parser edge case",
                    html_url="https://github.com/example/project/issues/7",
                    state="open",
                    repository_url="https://api.github.com/repos/example/project",
                    labels=["good first issue"],
                    comments=2,
                    updated_at="2026-12-01T10:00:00Z",
                )
            ],
        )


@pytest.mark.asyncio
async def test_discovery_scan_builds_bounded_unassigned_issue_query(monkeypatch):
    client = FakeGitHubClient()
    expected = QualificationResponse(
        github_url="https://github.com/example/project/issues/7",
        target_type="issue",
        repository_full_name="example/project",
        issue_number=7,
        readiness_tier="ready",
        score=90,
        signals=[
            QualificationSignal(
                id="issue_unclaimed",
                label="Unclaimed issue",
                status="pass",
                detail="Issue currently has no assignees.",
            ),
            QualificationSignal(
                id="license",
                label="Open-source license",
                status="pass",
                detail="Repository has a recognized license.",
            ),
        ],
        competing_prs=[],
        warnings=[],
        checked_at=datetime(2026, 12, 3, tzinfo=UTC),
    )

    async def fake_qualify(url, github_client, *, now=None):
        assert url == "https://github.com/example/project/issues/7"
        assert github_client is client
        return expected

    monkeypatch.setattr("app.discovery_engine.qualify_github_target", fake_qualify)
    result = await run_discovery_scan(
        client,
        DiscoveryScanRequest(
            query="parser bug", language="Python", limit=1, updated_within_days=90
        ),
        now=datetime(2026, 12, 3, tzinfo=UTC),
    )

    assert "is:open" in client.query
    assert "is:issue" in client.query
    assert "no:assignee" in client.query
    assert client.kwargs["per_page"] == 1
    assert result.searched_count == 1
    assert result.qualified_count == 1
    assert result.candidates[0].recommendation == "contribute"
    # Skill 30 + good-first-issue 20 + clarity 8 + unknown activity 5 + fresh 10.
    assert result.candidates[0].score == 73


@pytest.mark.asyncio
async def test_discovery_scan_does_not_promote_unverified_candidate(monkeypatch):
    client = FakeGitHubClient()

    async def fail_qualify(url, github_client, *, now=None):
        raise GitHubUpstreamError("GitHub unavailable")

    monkeypatch.setattr("app.discovery_engine.qualify_github_target", fail_qualify)
    result = await run_discovery_scan(
        client,
        DiscoveryScanRequest(query="parser bug", limit=1),
        now=datetime(2026, 12, 3, tzinfo=UTC),
    )

    assert result.qualified_count == 0
    assert result.candidates[0].recommendation == "review"
    assert result.candidates[0].score == 0
    assert result.candidates[0].qualification is None


def test_discovery_scan_request_is_strictly_bounded():
    with pytest.raises(ValueError):
        DiscoveryScanRequest(query="x")
    with pytest.raises(ValueError):
        DiscoveryScanRequest(query="good first issue", limit=50)


@pytest.mark.asyncio
async def test_discovery_scan_never_promotes_assigned_or_unlicensed_issue(monkeypatch):
    client = FakeGitHubClient()
    qualification = QualificationResponse(
        github_url="https://github.com/example/project/issues/7",
        target_type="issue",
        repository_full_name="example/project",
        issue_number=7,
        readiness_tier="ready",
        score=90,
        signals=[
            QualificationSignal(
                id="issue_unclaimed",
                label="Unclaimed issue",
                status="warn",
                detail="Issue already has an assignee.",
            ),
            QualificationSignal(
                id="license",
                label="Open-source license",
                status="warn",
                detail="No standard license metadata detected.",
            ),
        ],
        competing_prs=[],
        warnings=[],
        checked_at=datetime(2026, 12, 3, tzinfo=UTC),
    )

    async def fake_qualify(url, github_client, *, now=None):
        return qualification

    monkeypatch.setattr("app.discovery_engine.qualify_github_target", fake_qualify)
    result = await run_discovery_scan(
        client,
        DiscoveryScanRequest(query="parser bug", limit=1),
        now=datetime(2026, 12, 3, tzinfo=UTC),
    )

    assert result.candidates[0].recommendation == "skip"
    assert any("assignee" in reason for reason in result.candidates[0].reasons)
