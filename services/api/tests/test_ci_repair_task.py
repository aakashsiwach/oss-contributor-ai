"""CI failure remediation task creation tests."""

from types import SimpleNamespace

import pytest

from app import worker
from app.models import BackgroundJob, ContributionTask, User, UserPreference


@pytest.mark.asyncio
async def test_actionable_ci_failure_creates_one_pinned_review_gated_workflow(
    db_session, monkeypatch
) -> None:
    owner = User(github_user_id=99301, github_login="ci-repair-owner", access_status="approved")
    db_session.add(owner)
    db_session.flush()
    pref = UserPreference(
        user_id=owner.id,
        ci_monitor_enabled=True,
        ci_repair_enabled=True,
        default_max_tokens=12000,
        default_max_wall_seconds=300,
    )
    db_session.add(pref)
    db_session.commit()

    def model_dump(**_kwargs):
        return {"files": []}

    async def inspect(_owner, _repo, _client, *, ref):
        return {
            "repository_full_name": "ci-repair-owner/project",
            "github_url": "https://github.com/ci-repair-owner/project",
            "ref_requested": ref,
            "commit_sha": ref,
            "status": "ready",
            "trust_warning": "Repository content is untrusted.",
            "osv_status": "not_configured",
            "detected_stack": SimpleNamespace(model_dump=model_dump),
            "repo_map": SimpleNamespace(model_dump=model_dump),
            "project_docs": [],
            "dependencies": [],
            "vulnerabilities": [],
            "analysis_findings": [],
        }

    monkeypatch.setattr(worker, "inspect_repository", inspect)
    failure = {
        "repository": "ci-repair-owner/project",
        "run_id": 77123,
        "run_url": "https://github.com/ci-repair-owner/project/actions/runs/77123",
        "head_sha": "a" * 40,
        "default_branch": "main",
        "workflow": "CI",
        "failed_jobs": [
            {
                "job_id": 88123,
                "name": "API tests",
                "category": "code_or_test",
                "log_excerpt": "AssertionError: expected 2 but received 1",
            }
        ],
    }

    created = await worker._create_ci_repair_task(
        db_session,
        owner=owner,
        pref=pref,
        failure=failure,
        client=object(),
    )

    assert created is not None
    task = db_session.query(ContributionTask).filter_by(user_id=owner.id).one()
    assert task.issue_number is None
    assert task.pinned_commit_sha == "a" * 40
    assert task.scope_controls["ci_repair"]["run_id"] == 77123
    workflow_jobs = (
        db_session.query(BackgroundJob)
        .filter_by(user_id=owner.id, job_type="contribution_workflow")
        .all()
    )
    assert len(workflow_jobs) == 1
    assert created["status"] == "queued"

    repeated = await worker._create_ci_repair_task(
        db_session,
        owner=owner,
        pref=pref,
        failure=failure,
        client=object(),
    )
    assert repeated is not None
    assert repeated["status"] == "already_exists"
    assert db_session.query(ContributionTask).filter_by(user_id=owner.id).count() == 1


@pytest.mark.parametrize(
    ("profile", "expected"),
    [
        (
            SimpleNamespace(
                autonomy_policy="autonomous_pr_submission",
                allowed_tools=["repository.read", "sandbox.write"],
            ),
            "autonomous_pr_submission",
        ),
        (
            SimpleNamespace(
                autonomy_policy="autonomous_pr_submission",
                allowed_tools=["sandbox.write"],
            ),
            "review_before_submit",
        ),
        (
            SimpleNamespace(
                autonomy_policy="review_before_submit",
                allowed_tools=["repository.read", "sandbox.write"],
            ),
            "review_before_submit",
        ),
        (
            SimpleNamespace(
                autonomy_policy="autonomous_pr_submission",
                allowed_tools=None,
            ),
            "review_before_submit",
        ),
        (
            SimpleNamespace(autonomy_policy="autonomous_pr_submission"),
            "review_before_submit",
        ),
        (None, "review_before_submit"),
    ],
    ids=[
        "ready-autonomous-profile",
        "missing-repository-read",
        "explicit-review-policy",
        "empty-capabilities",
        "missing-capabilities",
        "profile-not-ready",
    ],
)
def test_ci_repair_uses_only_ready_capable_coding_profile(
    monkeypatch, profile, expected
) -> None:
    def get_profile(_session, *, user_id, role):
        assert user_id == "owner"
        assert role == "coding"
        return profile

    monkeypatch.setattr(worker, "get_ready_agent_profile", get_profile)

    assert worker._ci_repair_autonomy_policy(object(), owner_id="owner") == expected
