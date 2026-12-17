"""Per-repository automation policy controls."""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth as auth_core
from app.db import get_db_session
from app.models import GitHubRepositoryAutomation, User

router = APIRouter(prefix="/api/v1/automation", tags=["repository-automation"])
DbSession = Annotated[Session, Depends(get_db_session)]
CurrentUser = Annotated[User, Depends(auth_core.require_user)]
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


class RepositoryAutomationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ci_failure_enabled: bool = False
    issue_automation_enabled: bool = False
    auto_merge_enabled: bool = False
    require_human_review: bool = True
    required_checks: list[str] = Field(default_factory=list, max_length=30)

    @classmethod
    def validate_checks(cls, values: list[str]) -> list[str]:
        return [value.strip()[:120] for value in values if value.strip()]


def _item(policy: GitHubRepositoryAutomation) -> dict:
    return {
        "repository_full_name": policy.repository_full_name,
        "default_branch": policy.default_branch,
        "ci_failure_enabled": policy.ci_failure_enabled,
        "issue_automation_enabled": policy.issue_automation_enabled,
        "auto_merge_enabled": policy.auto_merge_enabled,
        "require_human_review": policy.require_human_review,
        "required_checks": policy.required_checks or [],
        "updated_at": policy.updated_at.isoformat(),
    }


@router.get("/repositories")
def list_repository_automation(user: CurrentUser, session: DbSession) -> dict[str, list[dict]]:
    policies = session.scalars(
        select(GitHubRepositoryAutomation)
        .where(GitHubRepositoryAutomation.user_id == user.id)
        .order_by(GitHubRepositoryAutomation.repository_full_name.asc())
    )
    return {"items": [_item(policy) for policy in policies]}


@router.put("/repositories/{owner}/{repo}")
def update_repository_automation(
    owner: str,
    repo: str,
    payload: RepositoryAutomationUpdate,
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> dict:
    auth_core.enforce_csrf(request, auth_core.get_settings(request))
    full_name = f"{owner}/{repo}"
    if not _REPOSITORY.fullmatch(full_name):
        raise HTTPException(status_code=422, detail="Invalid GitHub repository name.")

    # Verify that the connected GitHub identity can access this repository. This
    # supports repositories in organizations without trusting caller-supplied owners.
    from app.routes.connected_github import _access_token, _github_request

    token = _access_token(request, user, session)
    upstream = _github_request(request, token, "GET", f"/repos/{full_name}")
    canonical = str(upstream.get("full_name") or "")
    if canonical.casefold() != full_name.casefold():
        raise HTTPException(status_code=404, detail="GitHub repository could not be verified.")

    policy = session.scalars(
        select(GitHubRepositoryAutomation).where(
            GitHubRepositoryAutomation.user_id == user.id,
            GitHubRepositoryAutomation.repository_full_name == canonical,
        )
    ).one_or_none()
    if policy is None:
        policy = GitHubRepositoryAutomation(
            user_id=user.id,
            repository_full_name=canonical,
        )
        session.add(policy)

    policy.default_branch = str(upstream.get("default_branch") or "main")[:250]
    policy.ci_failure_enabled = payload.ci_failure_enabled
    policy.issue_automation_enabled = payload.issue_automation_enabled
    # Auto-merge remains opt-in and is inert until the complete merge-gate evaluator
    # and post-merge verification are enabled for this repository.
    policy.auto_merge_enabled = payload.auto_merge_enabled
    policy.require_human_review = payload.require_human_review
    checks = list(
        dict.fromkeys(item.strip()[:120] for item in payload.required_checks if item.strip())
    )
    policy.required_checks = checks[:30]
    session.commit()
    session.refresh(policy)
    return _item(policy)


@router.delete("/repositories/{owner}/{repo}", status_code=204)
def delete_repository_automation(
    owner: str,
    repo: str,
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> None:
    auth_core.enforce_csrf(request, auth_core.get_settings(request))
    full_name = f"{owner}/{repo}"
    policy = session.scalars(
        select(GitHubRepositoryAutomation).where(
            GitHubRepositoryAutomation.user_id == user.id,
            GitHubRepositoryAutomation.repository_full_name == full_name,
        )
    ).one_or_none()
    if policy is not None:
        session.delete(policy)
        session.commit()
