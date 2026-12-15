"""Deterministic GitHub Actions, contribution and quality insights."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import auth_common_responses, owned_by, require_user
from app.db import get_db_session
from app.github_client import GitHubAPIError, GitHubClient
from app.models import GitHubBuildRun, RepoContext, User
from app.routes.github import get_github_client
from app.schemas import ErrorResponse

router = APIRouter(prefix="/api/v1/insights", tags=["insights"])
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[User, Depends(require_user)]
COMMON = auth_common_responses(ErrorResponse)
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def _repo(value: str) -> str:
    value = value.strip()
    if not _REPOSITORY.fullmatch(value) or ".." in value:
        raise HTTPException(status_code=422, detail="Use a valid owner/repository name.")
    return value


async def _github(client: GitHubClient, path: str, *, params: dict[str, Any] | None = None) -> Any:
    try:
        return await client._request_json("GET", path, params=params)
    except GitHubAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after)} if exc.retry_after else None,
        ) from exc


MAX_OWNED_CI_REPOSITORIES = 100
OWNED_REPOSITORY_PAGE_SIZE = 100


async def _owned_repositories(client: GitHubClient) -> list[dict[str, Any]]:
    """List only repositories owned by the authenticated account, never org/collaborator repos."""
    identity = await _github(client, "/user")
    login = identity.get("login")
    if not isinstance(login, str) or not login:
        raise HTTPException(status_code=401, detail="Reconnect GitHub to identify your account.")

    repositories: dict[int, dict[str, Any]] = {}
    if str(getattr(client, "_token", getattr(client, "token", ""))).startswith("ghu_"):
        installations_payload = await _github(
            client, "/user/installations", params={"per_page": 100}
        )
        installations = installations_payload.get("installations", [])
        for installation in installations:
            if not isinstance(installation, dict) or not installation.get("id"):
                continue
            installation_id = int(installation["id"])
            for page in range(1, 11):
                payload = await _github(
                    client,
                    f"/user/installations/{installation_id}/repositories",
                    params={"per_page": OWNED_REPOSITORY_PAGE_SIZE, "page": page},
                )
                batch = payload.get("repositories", []) if isinstance(payload, dict) else []
                for item in batch:
                    if not isinstance(item, dict):
                        continue
                    repo_owner = (item.get("owner") or {}).get("login")
                    repo_id = item.get("id")
                    if (
                        repo_id is not None
                        and isinstance(repo_owner, str)
                        and repo_owner.casefold() == login.casefold()
                    ):
                        repositories[int(repo_id)] = item
                total = int(payload.get("total_count") or 0)
                if (
                    len(batch) < OWNED_REPOSITORY_PAGE_SIZE
                    or page * OWNED_REPOSITORY_PAGE_SIZE >= total
                ):
                    break
                if len(repositories) >= MAX_OWNED_CI_REPOSITORIES:
                    break
            if len(repositories) >= MAX_OWNED_CI_REPOSITORIES:
                break
    else:
        for page in range(1, 11):
            batch = await _github(
                client,
                "/user/repos",
                params={
                    "affiliation": "owner",
                    "visibility": "all",
                    "sort": "pushed",
                    "direction": "desc",
                    "per_page": OWNED_REPOSITORY_PAGE_SIZE,
                    "page": page,
                },
            )
            if not isinstance(batch, list):
                break
            for item in batch:
                if not isinstance(item, dict):
                    continue
                repo_owner = (item.get("owner") or {}).get("login")
                repo_id = item.get("id")
                if (
                    repo_id is not None
                    and isinstance(repo_owner, str)
                    and repo_owner.casefold() == login.casefold()
                ):
                    repositories[int(repo_id)] = item
            if len(batch) < OWNED_REPOSITORY_PAGE_SIZE:
                break
            if len(repositories) >= MAX_OWNED_CI_REPOSITORIES:
                break

    return sorted(
        repositories.values(),
        key=lambda item: str(item.get("pushed_at") or item.get("updated_at") or ""),
        reverse=True,
    )[:MAX_OWNED_CI_REPOSITORIES]


def _persist_build_run(
    session: Session, owner: User, repository: str, item: dict[str, Any]
) -> None:
    run_id = int(item["id"])
    record = session.scalars(
        select(GitHubBuildRun).where(
            GitHubBuildRun.user_id == owner.id,
            GitHubBuildRun.repository_full_name == repository,
            GitHubBuildRun.workflow_run_id == run_id,
        )
    ).one_or_none()
    values = {
        "workflow_name": str(item.get("name") or item.get("display_title") or "Workflow")[:250],
        "branch_name": item.get("head_branch"),
        "head_sha": item.get("head_sha"),
        "event": item.get("event"),
        "status": str(item.get("status") or "unknown"),
        "conclusion": item.get("conclusion"),
        "html_url": str(item.get("html_url") or ""),
        "run_number": item.get("run_number"),
        "run_attempt": item.get("run_attempt"),
        "snapshot": item,
        "upstream_created_at": datetime.fromisoformat(item["created_at"])
        if item.get("created_at")
        else None,
        "upstream_updated_at": datetime.fromisoformat(item["updated_at"])
        if item.get("updated_at")
        else None,
    }
    if record is None:
        session.add(
            GitHubBuildRun(
                user_id=owner.id,
                repository_full_name=repository,
                workflow_run_id=run_id,
                **values,
            )
        )
    else:
        for key, value in values.items():
            setattr(record, key, value)


@router.get("/owned-repositories/ci-health/scan", responses=COMMON)
async def scan_owned_repository_ci(
    client: Annotated[GitHubClient, Depends(get_github_client)],
    owner: Owner,
    session: DbSession,
    per_repository: Annotated[int, Query(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Refresh recent default-branch Actions health for up to 100 personally owned repos."""
    repositories = await _owned_repositories(client)
    semaphore = asyncio.Semaphore(4)

    async def inspect(item: dict[str, Any]) -> dict[str, Any]:
        full_name = str(item.get("full_name") or "")
        default_branch = str(item.get("default_branch") or "")
        if not full_name or not default_branch:
            return {
                "repository": full_name,
                "default_branch": default_branch or None,
                "state": "unavailable",
                "reason": "Repository metadata did not include a default branch.",
                "runs": [],
            }
        async with semaphore:
            try:
                payload = await _github(
                    client,
                    f"/repos/{full_name}/actions/runs",
                    params={"branch": default_branch, "per_page": per_repository, "page": 1},
                )
                runs = [
                    run
                    for run in payload.get("workflow_runs", [])
                    if isinstance(run, dict) and run.get("id")
                ]
                return {
                    "repository": full_name,
                    "default_branch": default_branch,
                    "state": "no_workflows" if not runs else "healthy",
                    "reason": None,
                    "runs": runs,
                    "total_count": int(payload.get("total_count") or 0),
                }
            except HTTPException as exc:
                return {
                    "repository": full_name,
                    "default_branch": default_branch,
                    "state": "unavailable",
                    "reason": str(exc.detail),
                    "runs": [],
                }

    results = await asyncio.gather(*(inspect(item) for item in repositories))
    for result in results:
        if result["state"] == "unavailable":
            continue
        for run in result["runs"]:
            _persist_build_run(session, owner, result["repository"], run)
        latest = result["runs"][0] if result["runs"] else None
        if latest:
            result["state"] = (
                "in_progress"
                if latest.get("status") == "in_progress"
                else "failing"
                if latest.get("conclusion") not in (None, "success", "neutral", "skipped")
                else "healthy"
            )
        result["latest_run"] = (
            {
                "id": latest.get("id"),
                "name": latest.get("name") or latest.get("display_title"),
                "status": latest.get("status"),
                "conclusion": latest.get("conclusion"),
                "html_url": latest.get("html_url"),
                "created_at": latest.get("created_at"),
                "updated_at": latest.get("updated_at"),
            }
            if latest
            else None
        )
        result.pop("runs", None)
    session.commit()
    counts = {
        state: sum(1 for item in results if item["state"] == state)
        for state in ("healthy", "failing", "in_progress", "no_workflows", "unavailable")
    }
    return {
        "account": owner.github_login,
        "repositories_scanned": len(results),
        "repository_limit": MAX_OWNED_CI_REPOSITORIES,
        "truncated": len(repositories) >= MAX_OWNED_CI_REPOSITORIES,
        "counts": counts,
        "items": results,
    }


@router.get("/builds", responses=COMMON)
async def list_builds(
    repository: Annotated[str, Query(min_length=3, max_length=205)],
    client: Annotated[GitHubClient, Depends(get_github_client)],
    owner: Owner,
    session: DbSession,
    per_page: Annotated[int, Query(ge=1, le=50)] = 20,
    page: Annotated[int, Query(ge=1, le=20)] = 1,
) -> dict[str, Any]:
    """Sync recent workflow runs to owner-scoped history and return the normalized feed."""
    name = _repo(repository)
    payload = await _github(
        client, f"/repos/{name}/actions/runs", params={"per_page": per_page, "page": page}
    )
    runs = payload.get("workflow_runs", [])
    for item in runs:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        run_id = int(item["id"])
        record = session.scalars(
            select(GitHubBuildRun).where(
                GitHubBuildRun.user_id == owner.id,
                GitHubBuildRun.repository_full_name == name,
                GitHubBuildRun.workflow_run_id == run_id,
            )
        ).one_or_none()
        values = {
            "workflow_name": str(item.get("name") or item.get("display_title") or "Workflow")[:250],
            "branch_name": item.get("head_branch"),
            "head_sha": item.get("head_sha"),
            "event": item.get("event"),
            "status": str(item.get("status") or "unknown"),
            "conclusion": item.get("conclusion"),
            "html_url": str(item.get("html_url") or ""),
            "run_number": item.get("run_number"),
            "run_attempt": item.get("run_attempt"),
            "snapshot": item,
            "upstream_created_at": datetime.fromisoformat(item["created_at"])
            if item.get("created_at")
            else None,
            "upstream_updated_at": datetime.fromisoformat(item["updated_at"])
            if item.get("updated_at")
            else None,
        }
        if record is None:
            session.add(
                GitHubBuildRun(
                    user_id=owner.id,
                    repository_full_name=name,
                    workflow_run_id=run_id,
                    **values,
                )
            )
        else:
            for key, value in values.items():
                setattr(record, key, value)
    session.commit()
    history = list(
        session.scalars(
            select(GitHubBuildRun)
            .where(
                GitHubBuildRun.user_id == owner.id,
                GitHubBuildRun.repository_full_name == name,
            )
            .order_by(GitHubBuildRun.upstream_updated_at.desc(), GitHubBuildRun.created_at.desc())
            .limit(per_page)
        )
    )
    return {
        "repository": name,
        "total_count": int(payload.get("total_count") or 0),
        "items": [
            {
                "id": row.workflow_run_id,
                "name": row.workflow_name,
                "event": row.event,
                "branch": row.branch_name,
                "sha": row.head_sha,
                "status": row.status,
                "conclusion": row.conclusion,
                "html_url": row.html_url,
                "created_at": row.snapshot.get("created_at"),
                "updated_at": row.snapshot.get("updated_at"),
                "run_number": row.run_number,
                "run_attempt": row.run_attempt,
            }
            for row in history
        ],
    }


@router.get("/builds/{run_id}/jobs", responses=COMMON)
async def list_build_jobs(
    run_id: int,
    repository: Annotated[str, Query(min_length=3, max_length=205)],
    client: Annotated[GitHubClient, Depends(get_github_client)],
    owner: Owner,
) -> dict[str, Any]:
    if run_id <= 0:
        raise HTTPException(status_code=422, detail="Invalid workflow run id.")
    name = _repo(repository)
    payload = await _github(
        client, f"/repos/{name}/actions/runs/{run_id}/jobs", params={"per_page": 100}
    )
    return {
        "run_id": run_id,
        "items": [
            {
                "id": job.get("id"),
                "name": job.get("name"),
                "status": job.get("status"),
                "conclusion": job.get("conclusion"),
                "started_at": job.get("started_at"),
                "completed_at": job.get("completed_at"),
                "html_url": job.get("html_url"),
                "steps": [
                    {
                        "name": step.get("name"),
                        "status": step.get("status"),
                        "conclusion": step.get("conclusion"),
                        "number": step.get("number"),
                    }
                    for step in job.get("steps", [])
                    if isinstance(step, dict)
                ],
            }
            for job in payload.get("jobs", [])
            if isinstance(job, dict)
        ],
    }


@router.get("/builds/{run_id}/jobs/{job_id}/logs", responses=COMMON)
async def get_build_job_logs(
    run_id: int,
    job_id: int,
    repository: Annotated[str, Query(min_length=3, max_length=205)],
    client: Annotated[GitHubClient, Depends(get_github_client)],
    owner: Owner,
) -> dict[str, Any]:
    """Do not forward GitHub's short-lived signed log redirect URL to the browser."""
    if run_id <= 0 or job_id <= 0:
        raise HTTPException(status_code=422, detail="Invalid workflow run or job id.")
    name = _repo(repository)
    try:
        payload = await _github(
            client, f"/repos/{name}/actions/runs/{run_id}/jobs", params={"per_page": 100}
        )
        jobs = payload.get("jobs", []) if isinstance(payload, dict) else []
        if not any(isinstance(job, dict) and int(job.get("id") or 0) == job_id for job in jobs):
            raise HTTPException(status_code=404, detail="Job does not belong to this workflow run.")
        owner_name, repo_name = name.split("/", 1)
        content = await client.download_job_logs(owner_name, repo_name, job_id)
        return {
            "run_id": run_id,
            "job_id": job_id,
            "content": content,
            "truncated": len(content) >= 500_000,
        }
    except GitHubAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers={"Retry-After": str(exc.retry_after)} if exc.retry_after else None,
        ) from exc


@router.get("/pull-requests", responses=COMMON)
async def list_authored_pull_requests(
    client: Annotated[GitHubClient, Depends(get_github_client)],
    owner: Owner,
    state: Annotated[str, Query(pattern="^(open|closed|all)$")] = "all",
    per_page: Annotated[int, Query(ge=1, le=50)] = 30,
) -> dict[str, Any]:
    """List PRs authored by the connected GitHub identity, including PRs made elsewhere."""
    user = await _github(client, "/user")
    login = user.get("login")
    if not isinstance(login, str) or not login:
        raise HTTPException(
            status_code=401, detail="Reconnect GitHub to read contribution history."
        )
    query = f"author:{login} is:pr" + (f" is:{state}" if state != "all" else "")
    result = await _github(
        client,
        "/search/issues",
        params={"q": query, "per_page": per_page, "sort": "updated", "order": "desc"},
    )
    return {
        "login": login,
        "total_count": int(result.get("total_count") or 0),
        "items": [
            {
                "id": item.get("id"),
                "number": item.get("number"),
                "title": item.get("title"),
                "html_url": item.get("html_url"),
                "state": item.get("state"),
                "updated_at": item.get("updated_at"),
                "created_at": item.get("created_at"),
                "closed_at": item.get("closed_at"),
                "repository_url": item.get("repository_url"),
                "comments": item.get("comments"),
                "labels": [
                    label.get("name") for label in item.get("labels", []) if isinstance(label, dict)
                ],
            }
            for item in result.get("items", [])
            if isinstance(item, dict)
        ],
    }


@router.get("/pull-requests/{repository_owner}/{repository_name}/{number}", responses=COMMON)
async def pull_request_activity(
    repository_owner: str,
    repository_name: str,
    number: int,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    owner: Owner,
) -> dict[str, Any]:
    """Review decisions, discussion, commits and check-runs for a specific PR."""
    name = _repo(f"{repository_owner}/{repository_name}")
    if number <= 0:
        raise HTTPException(status_code=422, detail="Invalid pull request number.")
    pr = await _github(client, f"/repos/{name}/pulls/{number}")
    reviews = await _github(
        client, f"/repos/{name}/pulls/{number}/reviews", params={"per_page": 100}
    )
    comments = await _github(
        client, f"/repos/{name}/issues/{number}/comments", params={"per_page": 100}
    )
    review_comments = await _github(
        client, f"/repos/{name}/pulls/{number}/comments", params={"per_page": 100}
    )
    commits = await _github(
        client, f"/repos/{name}/pulls/{number}/commits", params={"per_page": 100}
    )
    head_sha = (pr.get("head") or {}).get("sha")
    checks = (
        await _github(
            client, f"/repos/{name}/commits/{head_sha}/check-runs", params={"per_page": 100}
        )
        if head_sha
        else {"check_runs": []}
    )
    return {
        "pull_request": {
            "number": pr.get("number"),
            "title": pr.get("title"),
            "state": pr.get("state"),
            "draft": pr.get("draft"),
            "merged": pr.get("merged"),
            "html_url": pr.get("html_url"),
            "created_at": pr.get("created_at"),
            "updated_at": pr.get("updated_at"),
            "closed_at": pr.get("closed_at"),
            "merged_at": pr.get("merged_at"),
            "mergeable_state": pr.get("mergeable_state"),
            "base": (pr.get("base") or {}).get("ref"),
            "head": (pr.get("head") or {}).get("ref"),
            "head_sha": head_sha,
        },
        "reviews": reviews if isinstance(reviews, list) else reviews.get("items", []),
        "comments": comments if isinstance(comments, list) else comments.get("items", []),
        "review_comments": (
            review_comments
            if isinstance(review_comments, list)
            else review_comments.get("items", [])
        ),
        "commits": [
            {
                "sha": item.get("sha"),
                "message": (item.get("commit") or {}).get("message"),
                "html_url": item.get("html_url"),
            }
            for item in commits
            if isinstance(item, dict)
        ],
        "checks": checks.get("check_runs", []),
    }


@router.get("/quality", responses=COMMON)
def quality_overview(session: DbSession, owner: Owner) -> dict[str, Any]:
    """Aggregate persisted repository inspection evidence without invoking AI."""
    records = list(
        session.scalars(
            select(RepoContext)
            .where(owned_by(RepoContext, owner.id))
            .order_by(RepoContext.created_at.desc())
            .limit(100)
        )
    )
    findings: list[dict[str, Any]] = []
    dependency_count = 0
    for record in records:
        findings.extend(
            {**item, "repository": record.repository_full_name, "source": "osv"}
            for item in record.vulnerabilities or []
        )
        findings.extend(
            {**item, "repository": record.repository_full_name, "source": "static"}
            for item in record.analysis_findings or []
        )
        dependency_count += len(record.dependencies or [])
    severity = {"critical": 0, "high": 0, "medium": 0, "low": 0, "unknown": 0}
    for finding in findings:
        raw_level = (
            str(finding.get("severity") or finding.get("level") or "unknown").strip().lower()
        )
        if raw_level in {"critical", "high", "low"}:
            bucket = raw_level
        elif raw_level in {"medium", "moderate", "moderately"}:
            bucket = "medium"
        elif raw_level.startswith(("cvss_v3:", "cvss_v4:")):
            try:
                score = float(raw_level.split(":", 1)[1].strip())
            except ValueError:
                bucket = "unknown"
            else:
                bucket = (
                    "critical"
                    if score >= 9.0
                    else "high"
                    if score >= 7.0
                    else "medium"
                    if score >= 4.0
                    else "low"
                    if score > 0
                    else "unknown"
                )
        elif raw_level in {"informational", "info"}:
            bucket = "low"
        else:
            bucket = "unknown"
        severity[bucket] += 1
    return {
        "repositories_scanned": len({record.repository_full_name for record in records}),
        "scan_records": len(records),
        "dependencies_observed": dependency_count,
        "findings_count": len(findings),
        "severity": severity,
        "findings": findings[:200],
        "updated_at": records[0].updated_at.isoformat() if records else None,
        "note": "Scanner signals are not confirmed vulnerabilities. Inspect the evidence and reproduce before remediation.",
    }
