"""Signed GitHub webhook ingestion and repository automation policy tests."""

import hashlib
import hmac
import json
import uuid

from app.models import (
    BackgroundJob,
    GitHubRepositoryAutomation,
    GitHubWebhookDelivery,
    User,
)


def _signed_headers(body: bytes, delivery_id: str, event: str = "issues") -> dict[str, str]:
    secret = "test-github-webhook-secret"
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return {
        "X-Hub-Signature-256": f"sha256={signature}",
        "X-GitHub-Delivery": delivery_id,
        "X-GitHub-Event": event,
        "Content-Type": "application/json",
    }


def test_github_webhook_rejects_invalid_signature(api_client, monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-github-webhook-secret")
    response = api_client.post(
        "/api/v1/webhooks/github",
        content=b'{"repository":{"full_name":"owner/repo"}}',
        headers={
            "X-Hub-Signature-256": "sha256=invalid",
            "X-GitHub-Delivery": str(uuid.uuid4()),
            "X-GitHub-Event": "issues",
        },
    )
    assert response.status_code == 401


def test_github_issue_webhook_is_idempotent_and_queues_only_opted_in_owner(
    api_client, session_factory, monkeypatch
):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-github-webhook-secret")
    owner_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=owner_id,
            github_user_id=8_000_000 + uuid.uuid4().int % 900_000,
            github_login="automation-owner",
            access_status="approved",
        )
        session.add(user)
        session.flush()  # Persist the FK parent before its repository automation.
        session.add(
            GitHubRepositoryAutomation(
                user_id=owner_id,
                repository_full_name="sample-org/sample-repo",
                default_branch="main",
                issue_automation_enabled=True,
                ci_failure_enabled=False,
                auto_merge_enabled=False,
                require_human_review=True,
                required_checks=[],
            )
        )
        session.commit()

    delivery_id = str(uuid.uuid4())
    payload = {
        "action": "opened",
        "repository": {"full_name": "sample-org/sample-repo"},
        "issue": {
            "number": 42,
            "title": "Fix the parser",
            "state": "open",
            "html_url": "https://github.com/sample-org/sample-repo/issues/42",
        },
    }
    body = json.dumps(payload).encode()
    headers = _signed_headers(body, delivery_id)

    with api_client as client:
        client.app.state.session_factory = session_factory
        first = client.post("/api/v1/webhooks/github", content=body, headers=headers)
        assert first.status_code == 202, first.text
        assert first.json()["status"] == "accepted"
        assert len(first.json()["queued_jobs"]) == 1

        second = client.post("/api/v1/webhooks/github", content=body, headers=headers)
        assert second.status_code == 202, second.text
        assert second.json()["status"] == "duplicate"
        assert second.json()["queued_jobs"] == first.json()["queued_jobs"]

    with session_factory() as session:
        jobs = list(
            session.query(BackgroundJob).filter_by(
                user_id=owner_id,
                job_type="scheduled_discovery",
            )
        )
        receipts = list(session.query(GitHubWebhookDelivery).filter_by(delivery_id=delivery_id))
        assert len(jobs) == 1
        assert jobs[0].payload["repository"] == "sample-org/sample-repo"
        assert jobs[0].payload["selected_issue_urls"] == [
            "https://github.com/sample-org/sample-repo/issues/42"
        ]
        assert len(receipts) == 1
        assert receipts[0].processing_status == "accepted"


def test_github_issue_webhook_does_not_queue_when_repo_policy_is_disabled(
    api_client, session_factory, monkeypatch
):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-github-webhook-secret")
    owner_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=owner_id,
            github_user_id=9_000_000 + uuid.uuid4().int % 900_000,
            github_login="disabled-owner",
            access_status="approved",
        )
        session.add(user)
        session.flush()  # Persist the FK parent before its repository automation.
        session.add(
            GitHubRepositoryAutomation(
                user_id=owner_id,
                repository_full_name="sample-org/disabled-repo",
                issue_automation_enabled=False,
            )
        )
        session.commit()

    delivery_id = str(uuid.uuid4())
    body = json.dumps(
        {
            "action": "opened",
            "repository": {"full_name": "sample-org/disabled-repo"},
            "issue": {
                "number": 7,
                "title": "Question",
                "state": "open",
                "html_url": "https://github.com/sample-org/disabled-repo/issues/7",
            },
        }
    ).encode()
    with api_client as client:
        client.app.state.session_factory = session_factory
        response = client.post(
            "/api/v1/webhooks/github",
            content=body,
            headers=_signed_headers(body, delivery_id),
        )
    assert response.status_code == 202
    assert response.json()["status"] == "ignored"
    with session_factory() as session:
        assert (
            session.query(BackgroundJob)
            .filter_by(user_id=owner_id, job_type="scheduled_discovery")
            .count()
            == 0
        )


def test_failed_default_branch_workflow_queues_targeted_ci_job(
    api_client, session_factory, monkeypatch
):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-github-webhook-secret")
    owner_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=owner_id,
            github_user_id=10_000_000 + uuid.uuid4().int % 900_000,
            github_login="ci-owner",
            access_status="approved",
        )
        session.add(user)
        session.flush()  # Persist the FK parent before its repository automation.
        session.add(
            GitHubRepositoryAutomation(
                user_id=owner_id,
                repository_full_name="sample-org/ci-repo",
                default_branch="main",
                ci_failure_enabled=True,
                issue_automation_enabled=False,
            )
        )
        session.commit()

    delivery_id = str(uuid.uuid4())
    body = json.dumps(
        {
            "action": "completed",
            "repository": {"full_name": "sample-org/ci-repo"},
            "workflow_run": {
                "id": 99123,
                "head_branch": "main",
                "head_sha": "a" * 40,
                "conclusion": "failure",
            },
        }
    ).encode()
    with api_client as client:
        client.app.state.session_factory = session_factory
        response = client.post(
            "/api/v1/webhooks/github",
            content=body,
            headers=_signed_headers(body, delivery_id, event="workflow_run"),
        )
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "accepted"
    with session_factory() as session:
        job = (
            session.query(BackgroundJob)
            .filter_by(user_id=owner_id, job_type="ci_health_scan")
            .one()
        )
        assert job.payload["repository_full_name"] == "sample-org/ci-repo"
        assert job.payload["workflow_run_id"] == 99123


def test_security_issue_webhook_is_held_for_manual_triage(api_client, session_factory, monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-github-webhook-secret")
    owner_id = uuid.uuid4()
    with session_factory() as session:
        user = User(
            id=owner_id,
            github_user_id=11_000_000 + uuid.uuid4().int % 900_000,
            github_login="security-owner",
            access_status="approved",
        )
        session.add(user)
        session.flush()  # Persist the FK parent before its repository automation.
        session.add(
            GitHubRepositoryAutomation(
                user_id=owner_id,
                repository_full_name="sample-org/secure-repo",
                issue_automation_enabled=True,
            )
        )
        session.commit()

    delivery_id = str(uuid.uuid4())
    body = json.dumps(
        {
            "action": "opened",
            "repository": {"full_name": "sample-org/secure-repo"},
            "issue": {
                "number": 99,
                "title": "Security vulnerability disclosure",
                "state": "open",
                "html_url": "https://github.com/sample-org/secure-repo/issues/99",
                "labels": [{"name": "security"}],
            },
        }
    ).encode()
    with api_client as client:
        client.app.state.session_factory = session_factory
        response = client.post(
            "/api/v1/webhooks/github",
            content=body,
            headers=_signed_headers(body, delivery_id),
        )
    assert response.status_code == 202
    assert response.json()["status"] == "ignored"
    with session_factory() as session:
        assert (
            session.query(BackgroundJob)
            .filter_by(user_id=owner_id, job_type="scheduled_discovery")
            .count()
            == 0
        )


def test_github_webhook_rejects_oversized_content_length(api_client, monkeypatch):
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "test-github-webhook-secret")
    response = api_client.post(
        "/api/v1/webhooks/github",
        content=b"",
        headers={
            "Content-Length": "1048577",
            "X-Hub-Signature-256": "sha256=unused",
            "X-GitHub-Delivery": str(uuid.uuid4()),
            "X-GitHub-Event": "issues",
        },
    )
    assert response.status_code == 413
    assert response.json()["detail"] in {
        "GitHub webhook payload is too large.",
        "Request body is too large.",
    }
