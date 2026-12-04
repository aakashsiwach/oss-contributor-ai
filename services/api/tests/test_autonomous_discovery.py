import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import worker
from app.discovery_engine import (
    DiscoveryScanRequest,
    run_discovery_scan,
    run_public_repository_discovery,
)
from app.discovery_scheduler import enqueue_due_discovery_jobs
from app.models import (
    BackgroundJob,
    ContributionTask,
    ContributionWorkflow,
    SavedOpportunity,
    User,
    UserPreference,
)
from app.schemas import (
    DiscoveryQueueRequest,
    IssueItem,
    IssueSearchResponse,
    QualificationResponse,
    QualificationSignal,
    RepositoryItem,
    RepositorySearchResponse,
    UserPreferenceUpdate,
)


def _qualification():
    return QualificationResponse(
        github_url="https://github.com/example/parser/issues/7",
        target_type="issue",
        repository_full_name="example/parser",
        issue_number=7,
        readiness_tier="ready",
        score=90,
        signals=[
            QualificationSignal(
                id="issue_unclaimed",
                label="Unclaimed issue",
                status="pass",
                detail="Issue has no assignee.",
            ),
            QualificationSignal(
                id="license",
                label="Open-source license",
                status="pass",
                detail="A recognized license exists.",
            ),
        ],
        competing_prs=[],
        warnings=[],
        checked_at=datetime(2026, 12, 3, tzinfo=UTC),
    )


class DiscoveryGitHub:
    def __init__(self):
        self.repository_queries = []
        self.issue_queries = []

    async def search_repositories(self, query, **kwargs):
        self.repository_queries.append(query)
        return RepositorySearchResponse(
            total_count=1,
            page=1,
            per_page=kwargs["per_page"],
            items=[
                RepositoryItem(
                    id=987,
                    full_name="example/parser",
                    description="A parser library",
                    html_url="https://github.com/example/parser",
                    language="Python",
                    stargazers_count=120,
                    open_issues_count=8,
                    updated_at="2026-12-02T10:00:00Z",
                )
            ],
        )

    async def search_issues(self, query, **kwargs):
        self.issue_queries.append(query)
        return IssueSearchResponse(
            total_count=1,
            page=1,
            per_page=kwargs["per_page"],
            items=[
                IssueItem(
                    id=654,
                    number=7,
                    title="Handle empty parser input",
                    html_url="https://github.com/example/parser/issues/7",
                    state="open",
                    repository_url="https://api.github.com/repos/example/parser",
                    labels=["good first issue"],
                    comments=1,
                    updated_at="2026-12-02T10:00:00Z",
                )
            ],
        )


@pytest.mark.asyncio
async def test_public_repository_discovery_searches_repos_then_qualifies_repo_issues(monkeypatch):
    client = DiscoveryGitHub()

    async def fake_qualify(url, github_client, *, now=None):
        assert url == "https://github.com/example/parser/issues/7"
        assert github_client is client
        return _qualification()

    monkeypatch.setattr("app.discovery_engine.qualify_github_target", fake_qualify)
    result = await run_public_repository_discovery(
        client,
        preferred_languages=["Python"],
        preferred_topics=["cli"],
        excluded_repositories=[],
        now=datetime(2026, 12, 3, tzinfo=UTC),
    )

    assert result.searched_repositories == 1
    assert result.searched_issues == 1
    assert result.qualified_count == 1
    assert result.candidates[0].recommendation == "contribute"
    assert any("language:Python" in query for query in client.repository_queries)
    assert any("topic:cli" in query for query in client.repository_queries)
    assert "archived:false" in client.repository_queries[0]
    assert "is:public" in client.repository_queries[0]
    assert any("repo:example/parser" in query for query in client.issue_queries)
    assert any('label:"help wanted"' in query for query in client.issue_queries)


@pytest.mark.asyncio
async def test_discovery_scan_can_be_scoped_to_one_public_repository(monkeypatch):
    client = DiscoveryGitHub()

    async def fake_qualify(url, github_client, *, now=None):
        return _qualification()

    monkeypatch.setattr("app.discovery_engine.qualify_github_target", fake_qualify)
    result = await run_discovery_scan(
        client,
        DiscoveryScanRequest(
            query="good first issue", repository="example/parser", label="bug", limit=1
        ),
        now=datetime(2026, 12, 3, tzinfo=UTC),
    )
    assert result.searched_count == 1
    assert "repo:example/parser" in client.issue_queries[0]
    assert "label:bug" in client.issue_queries[0]


def test_schedule_cron_is_valid_and_rate_limited():
    assert UserPreferenceUpdate(schedule_cron="0 9 * * *").schedule_cron == "0 9 * * *"
    with pytest.raises(ValueError):
        UserPreferenceUpdate(schedule_cron="not a cron")
    with pytest.raises(ValueError):
        UserPreferenceUpdate(schedule_cron="*/30 * * * *")


def test_discovery_handoff_request_is_scoped_to_repository_and_supported_label():
    request = DiscoveryQueueRequest(
        query="is:issue",
        repository="example/parser",
        label="bug",
        selected_issue_urls=["https://github.com/example/parser/issues/7"],
    )
    assert request.repository == "example/parser"
    assert request.label == "bug"
    with pytest.raises(ValueError):
        DiscoveryQueueRequest(query="is:issue", repository="example/parser", label="security")


def test_scheduler_enqueues_one_due_job_per_user_and_cron_slot(db_session, monkeypatch):
    user = User(github_user_id=123456, github_login="scheduled-user", access_status="approved")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    due_at = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
    pref = UserPreference(
        user_id=user.id,
        preferred_languages=["Python"],
        preferred_topics=["cli"],
        schedule_enabled=True,
        schedule_cron="0 9 * * *",
        created_at=due_at - timedelta(days=2),
        updated_at=due_at - timedelta(days=2),
    )
    db_session.add(pref)
    db_session.commit()

    monkeypatch.setattr(
        "app.discovery_scheduler.get_ready_agent_profile",
        lambda session, user_id, role: SimpleNamespace(allowed_tools=["repository.read"]),
    )
    now = due_at + timedelta(minutes=5)
    first = enqueue_due_discovery_jobs(db_session, now=now)
    second = enqueue_due_discovery_jobs(db_session, now=now)

    assert len(first) == 1
    assert second == []
    jobs = list(
        db_session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.user_id == user.id,
                BackgroundJob.job_type == "autonomous_discovery",
            )
        )
    )
    assert len(jobs) == 1
    assert jobs[0].payload["timezone"] == "UTC"


def test_scheduler_waits_for_next_slot_after_schedule_is_edited(db_session, monkeypatch):
    user = User(github_user_id=123457, github_login="edited-schedule", access_status="approved")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    due_at = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
    pref = UserPreference(
        user_id=user.id,
        schedule_enabled=True,
        schedule_cron="0 9 * * *",
        created_at=due_at,
        updated_at=due_at + timedelta(minutes=1),
    )
    db_session.add(pref)
    db_session.commit()
    monkeypatch.setattr(
        "app.discovery_scheduler.get_ready_agent_profile",
        lambda session, user_id, role: SimpleNamespace(allowed_tools=["repository.read"]),
    )

    assert enqueue_due_discovery_jobs(db_session, now=due_at + timedelta(minutes=5)) == []


def test_autonomous_discovery_respects_explicit_workflow_handoff_opt_out(db_session, monkeypatch):
    user = User(github_user_id=123459, github_login="discovery-opt-out", access_status="approved")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    db_session.add(
        UserPreference(
            user_id=user.id,
            preferred_languages=["Python"],
            autonomous_workflow_enabled=False,
        )
    )
    db_session.commit()
    monkeypatch.setattr(
        worker,
        "get_ready_agent_profile",
        lambda session, user_id, role: SimpleNamespace(allowed_tools=["repository.read"]),
    )
    scan = SimpleNamespace(
        repository_queries=1,
        searched_repositories=1,
        searched_issues=1,
        qualified_count=1,
        checked_at=datetime(2026, 12, 4, 9, 0, tzinfo=UTC),
        repositories=[],
        candidates=[
            SimpleNamespace(
                github_id=656,
                repository_full_name="example/parser",
                title="Handle empty parser input",
                html_url="https://github.com/example/parser/issues/9",
                score=95,
                updated_at=None,
                recommendation="contribute",
                reasons=["Repository and issue checks passed."],
                labels=["good first issue"],
            )
        ],
    )

    async def fake_discovery(*args, **kwargs):
        return scan

    monkeypatch.setattr(worker, "run_public_repository_discovery", fake_discovery)
    result = asyncio.run(
        worker._run_autonomous_public_discovery(
            db_session, SimpleNamespace(user_id=user.id), github_client=DiscoveryGitHub()
        )
    )
    handoff_jobs = list(
        db_session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.user_id == user.id,
                BackgroundJob.job_type == "scheduled_discovery",
            )
        )
    )
    assert handoff_jobs == []
    assert result["workflow_handoff_enabled"] is False
    assert result["handoff_queued"] is False


def test_autonomous_discovery_persists_candidates_and_queues_only_the_best_handoff(
    db_session, monkeypatch
):
    user = User(github_user_id=123458, github_login="discovery-only", access_status="approved")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    db_session.add(
        UserPreference(
            user_id=user.id,
            preferred_languages=["Python"],
            preferred_topics=["cli"],
            excluded_repositories=[],
            autonomous_workflow_enabled=True,
        )
    )
    db_session.commit()

    monkeypatch.setattr(
        worker,
        "get_ready_agent_profile",
        lambda session, user_id, role: SimpleNamespace(allowed_tools=["repository.read"]),
    )
    scan = SimpleNamespace(
        repository_queries=2,
        searched_repositories=1,
        searched_issues=1,
        qualified_count=1,
        checked_at=datetime(2026, 12, 4, 9, 0, tzinfo=UTC),
        repositories=[
            SimpleNamespace(
                id=987,
                full_name="example/parser",
                html_url="https://github.com/example/parser",
                description="A parser library",
                language="Python",
            )
        ],
        candidates=[
            SimpleNamespace(
                github_id=654,
                repository_full_name="example/parser",
                title="Handle empty parser input",
                html_url="https://github.com/example/parser/issues/7",
                score=98,
                updated_at=None,
                recommendation="contribute",
                reasons=["Repository and issue checks passed."],
                labels=["Good First Issue"],
            ),
            SimpleNamespace(
                github_id=655,
                repository_full_name="example/parser",
                title="Improve parser error message",
                html_url="https://github.com/example/parser/issues/8",
                score=76,
                updated_at=None,
                recommendation="contribute",
                reasons=["Repository and issue checks passed."],
                labels=["bug"],
            ),
        ],
    )

    async def fake_discovery(*args, **kwargs):
        return scan

    monkeypatch.setattr(worker, "run_public_repository_discovery", fake_discovery)
    result = asyncio.run(
        worker._run_autonomous_public_discovery(
            db_session, SimpleNamespace(user_id=user.id), github_client=DiscoveryGitHub()
        )
    )

    saved = list(
        db_session.scalars(select(SavedOpportunity).where(SavedOpportunity.user_id == user.id))
    )
    tasks = list(
        db_session.scalars(select(ContributionTask).where(ContributionTask.user_id == user.id))
    )
    workflows = list(
        db_session.scalars(
            select(ContributionWorkflow).where(ContributionWorkflow.user_id == user.id)
        )
    )
    assert {item.opportunity_type for item in saved} == {"repository", "issue"}
    assert len(tasks) == 0
    assert len(workflows) == 0
    handoff_jobs = list(
        db_session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.user_id == user.id,
                BackgroundJob.job_type == "scheduled_discovery",
            )
        )
    )
    assert len(handoff_jobs) == 1
    assert handoff_jobs[0].payload["selected_issue_urls"] == [
        "https://github.com/example/parser/issues/7"
    ]
    assert handoff_jobs[0].payload["repository"] == "example/parser"
    assert handoff_jobs[0].payload["label"] == "good first issue"
    assert result["saved_repository_count"] == 1
    assert result["saved_issue_count"] == 2
    assert result["candidate_results"][0]["score"] == 98
    assert result["handoff_queued"] is True
    assert result["handoff_issue_url"] == "https://github.com/example/parser/issues/7"
    assert result["created_task_count"] == 0
    assert result["created_workflow_count"] == 0
    assert result["created_pull_request_count"] == 0
    assert result["auto_merge"] is False

    repeated = asyncio.run(
        worker._run_autonomous_public_discovery(
            db_session, SimpleNamespace(user_id=user.id), github_client=DiscoveryGitHub()
        )
    )
    repeated_handoffs = list(
        db_session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.user_id == user.id,
                BackgroundJob.job_type == "scheduled_discovery",
            )
        )
    )
    assert len(repeated_handoffs) == 1
    assert repeated["handoff_created"] is False
    assert repeated["handoff_job_id"] == result["handoff_job_id"]
