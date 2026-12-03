from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import worker
from app.auth import OpportunityOwner, get_opportunity_owner
from app.main import app
from app.models import (
    BackgroundJob,
    ContributionTask,
    ContributionWorkflow,
    User,
)
from app.schemas import DiscoveryQueueRequest


class _Dumpable:
    def __init__(self, data):
        self.data = data

    def model_dump(self, mode="python"):
        return self.data


class _DiscoveryGitHub:
    async def get_issue(self, owner, repo, number):
        return {
            "id": 7654321,
            "state": "open",
            "assignees": [],
            "body": "The parser raises an error for an empty input.",
        }


def _candidate():
    return SimpleNamespace(
        github_id=7654321,
        number=14,
        title="Handle empty parser input",
        html_url="https://github.com/example/parser/issues/14",
        repository_full_name="example/parser",
        labels=["good first issue"],
        recommendation="contribute",
        score=94,
    )


def test_discovery_queue_request_is_bounded_and_validates_issue_urls():
    request = DiscoveryQueueRequest(
        query="parser bug",
        limit=10,
        max_tasks=2,
        selected_issue_urls=["https://github.com/example/parser/issues/14"],
    )
    assert request.selected_issue_urls == ["https://github.com/example/parser/issues/14"]

    with pytest.raises(ValueError):
        DiscoveryQueueRequest(query="parser bug", max_tasks=3)
    with pytest.raises(ValueError):
        DiscoveryQueueRequest(
            query="parser bug",
            selected_issue_urls=["https://example.com/not-a-github-issue"],
        )


def test_discovery_queue_endpoint_requires_ready_user_agent(
    api_client, session_factory, monkeypatch
):
    user = User(github_user_id=887766, github_login="handoff-user")
    with session_factory() as session:
        session.add(user)
        session.commit()
        session.refresh(user)

    monkeypatch.setitem(
        app.dependency_overrides,
        get_opportunity_owner,
        lambda: OpportunityOwner(user_id=user.id),
    )
    monkeypatch.setattr(
        "app.routes.jobs.get_ready_agent_profile",
        lambda session, user_id, role: SimpleNamespace(
            allowed_tools=["repository.read"],
            autonomy_policy="review_before_submit",
        ),
    )
    response = api_client.post(
        "/api/v1/jobs/discovery",
        headers={"X-Requested-With": "oss-contributor-ai"},
        json={
            "query": "parser bug",
            "limit": 5,
            "max_tasks": 1,
            "selected_issue_urls": ["https://github.com/example/parser/issues/14"],
        },
    )

    assert response.status_code == 202
    body = response.json()
    assert body["job_type"] == "scheduled_discovery"
    assert body["status"] == "queued"
    assert body["payload"]["selected_issue_urls"] == [
        "https://github.com/example/parser/issues/14"
    ]
    with session_factory() as session:
        jobs = list(session.scalars(select(BackgroundJob).where(BackgroundJob.user_id == user.id)))
        assert len(jobs) == 1


@pytest.mark.asyncio
async def test_scheduled_discovery_creates_one_task_and_workflow_then_deduplicates(
    db_session, monkeypatch
):
    user = User(github_user_id=887767, github_login="worker-handoff")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    profile = SimpleNamespace(
        allowed_tools=["repository.read"],
        autonomy_policy="review_before_submit",
        max_cost_usd=0.75,
    )
    monkeypatch.setattr(
        worker,
        "get_ready_agent_profile",
        lambda session, user_id, role: profile,
    )
    async def fake_scan(client, request):
        return _scan_result()

    async def fake_inspect(owner, repo, client):
        return {
            "repository_full_name": "example/parser",
            "github_url": "https://github.com/example/parser",
            "ref_requested": None,
            "commit_sha": "a" * 40,
            "status": "ready",
            "trust_warning": "Repository content is untrusted.",
            "osv_status": "completed",
            "detected_stack": _Dumpable({"languages": ["Python"], "test_commands": ["pytest"]}),
            "repo_map": _Dumpable({"files": ["src/parser.py"]}),
            "project_docs": [],
            "dependencies": [],
            "vulnerabilities": [],
            "analysis_findings": [],
        }

    monkeypatch.setattr(worker, "run_discovery_scan", fake_scan)
    monkeypatch.setattr(worker, "inspect_repository", fake_inspect)

    job = SimpleNamespace(
        user_id=user.id,
        payload={
            "query": "parser bug",
            "limit": 8,
            "max_tasks": 1,
            "selected_issue_urls": ["https://github.com/example/parser/issues/14"],
        },
    )
    client = _DiscoveryGitHub()

    first = await worker._run_scheduled_discovery(
        db_session, job, github_client=client
    )
    assert first["created_task_count"] == 1
    assert first["auto_merge"] is False
    assert len(first["created_workflows"]) == 1

    tasks = list(
        db_session.scalars(
            select(ContributionTask).where(ContributionTask.user_id == user.id)
        )
    )
    workflows = list(
        db_session.scalars(
            select(ContributionWorkflow).where(ContributionWorkflow.user_id == user.id)
        )
    )
    assert len(tasks) == 1
    assert len(workflows) == 1
    assert workflows[0].status == "queued"
    assert workflows[0].autonomy_policy == "review_before_submit"

    second = await worker._run_scheduled_discovery(
        db_session, job, github_client=client
    )
    assert second["created_task_count"] == 0
    assert second["skipped"][0]["reason"] == "already_has_workflow"


def _scan_result():
    return SimpleNamespace(
        query="parser bug is:open is:issue no:assignee",
        searched_count=1,
        qualified_count=1,
        candidates=[_candidate()],
        checked_at=datetime(2026, 12, 3, tzinfo=UTC),
    )
