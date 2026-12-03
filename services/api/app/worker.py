"""Stage 8 background worker loop & job handlers (ADR-0005 PostgreSQL job queue)."""

import asyncio
import logging
import os
import socket
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import github_pr_service, preferences_store
from app.auth import owned_by
from app.config import Settings, load_settings
from app.contribution_workflow_runner import (
    execute_workflow_stage,
    record_workflow_stage_failure,
)
from app.crypto import TokenCipher
from app.db import create_db_engine, create_session_factory
from app.github_client import GitHubAPIError, GitHubClient
from app.job_queue import claim_next_job, mark_job_failed, mark_job_succeeded
from app.models import (
    BackgroundJob,
    ContributionPullRequest,
    ContributionTask,
    ContributionWorkflow,
    RepoContext,
    TaskApproval,
)
from app.search_filters import build_issue_query
from app.task_lifecycle import TERMINAL_STATES
from app.user_github_client import get_user_github_client
from app.workflow_orchestrator import begin_stage

logger = logging.getLogger(__name__)


async def execute_claimed_job(
    session: Session,
    job: BackgroundJob,
    *,
    settings: Settings,
    github_client: GitHubClient | None,
) -> BackgroundJob:
    """Execute one claimed job and record structured result or backoff failure."""
    try:
        if job.job_type in {"scheduled_discovery", "pr_status_sync"} and github_client is None:
            if job.user_id is None:
                raise ValueError("GitHub background jobs must belong to a signed-in user.")
            worker_request = SimpleNamespace(
                app=SimpleNamespace(
                    state=SimpleNamespace(
                        settings=settings,
                        token_cipher=TokenCipher(settings.auth.token_encryption_keys),
                        http_client=None,
                    )
                )
            )
            github_client = get_user_github_client(worker_request, session, job.user_id)
        if job.job_type == "scheduled_discovery":
            result = await _run_scheduled_discovery(session, job, github_client=github_client)
        elif job.job_type == "pr_status_sync":
            result = await _run_pr_status_sync(session, job, github_client=github_client)
        elif job.job_type == "retention_cleanup":
            result = _run_retention_cleanup(session, job)
        elif job.job_type == "contribution_workflow":
            result = await _run_contribution_workflow(session, job, settings=settings)
        else:
            raise ValueError(f"Unsupported background job type '{job.job_type}'.")
    except (GitHubAPIError, ValueError) as exc:
        logger.warning("Background job %s (%s) failed: %s", job.id, job.job_type, exc)
        return mark_job_failed(session, job, error_detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Unexpected error in background job %s: %s", job.id, type(exc).__name__)
        return mark_job_failed(session, job, error_detail=f"{type(exc).__name__}: failed")

    return mark_job_succeeded(session, job, result=result)


async def _run_scheduled_discovery(
    session: Session,
    job: BackgroundJob,
    *,
    github_client: GitHubClient,
) -> dict[str, Any]:
    pref = preferences_store.get_or_create_preferences(session, owner_id=job.user_id)
    language = (
        str(job.payload.get("language") or "")
        or (pref.preferred_languages[0] if pref.preferred_languages else "")
    ) or None
    query = str(job.payload.get("query") or "good first issue").strip() or "good first issue"
    built = build_issue_query(query, language=language, no_assignee=True)
    res = await github_client.search_issues(built, per_page=10, page=1)
    excluded = {r.lower() for r in pref.excluded_repositories}
    filtered = [
        item.model_dump(mode="json")
        for item in res.items
        if item.html_url.lower().split("/issues/")[0].removeprefix("https://github.com/")
        not in excluded
    ]
    return {
        "query": built,
        "matched_count": len(filtered),
        "excluded_skipped": len(res.items) - len(filtered),
        "sample_urls": [item["html_url"] for item in filtered[:5]],
    }


async def _run_pr_status_sync(
    session: Session,
    job: BackgroundJob,
    *,
    github_client: GitHubClient,
) -> dict[str, Any]:
    prs = list(
        session.scalars(
            select(ContributionPullRequest).where(
                owned_by(ContributionPullRequest, job.user_id),
                ContributionPullRequest.pr_state == "open",
            )
        )
    )
    synced = 0
    for pr in prs:
        if job.cancel_requested:
            break
        await github_pr_service.sync_pull_request_status(
            session,
            pr_record=pr,
            task=None,
            owner_id=job.user_id,
            client=github_client,
        )
        synced += 1
    return {"synced_count": synced}


async def _run_contribution_workflow(
    session: Session,
    job: BackgroundJob,
    *,
    settings: Settings,
) -> dict[str, Any]:
    """Run one durable lifecycle stage and enqueue the next checkpoint."""
    from uuid import UUID

    workflow_id = UUID(str(job.payload.get("workflow_id", "")))
    workflow = session.get(ContributionWorkflow, workflow_id)
    if workflow is None or workflow.user_id != job.user_id:
        raise ValueError("Contribution workflow was not found for this job.")
    if workflow.status in {"paused", "cancelled", "completed", "failed"}:
        return {"workflow_id": str(workflow.id), "status": workflow.status}
    if job.cancel_requested or workflow.cancel_requested:
        workflow.status = "cancelled"
        workflow.ended_at = datetime.now(UTC)
        session.commit()
        return {"workflow_id": str(workflow.id), "status": "cancelled"}

    stage = str(job.payload.get("stage") or "")
    attempt = int(job.payload.get("attempt") or 1)
    run = begin_stage(
        session,
        workflow=workflow,
        stage=stage,
        attempt=attempt,
        input_data={"task_id": str(workflow.task_id), "correlation_id": workflow.correlation_id},
    )
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(3600.0), follow_redirects=False
        ) as http_client:
            result = await execute_workflow_stage(
                session,
                workflow=workflow,
                run=run,
                settings=settings,
                http_client=http_client,
            )
    except Exception as exc:  # noqa: BLE001
        session.rollback()
        session.refresh(workflow)
        session.refresh(run)
        record_workflow_stage_failure(
            session,
            workflow=workflow,
            run=run,
            error=exc,
        )
        logger.warning(
            "Contribution workflow %s stage %s failed (%s)",
            workflow.id,
            stage,
            type(exc).__name__,
        )
        return {"workflow_id": str(workflow.id), "stage": stage, "status": "failed"}

    return result


def _run_retention_cleanup(session: Session, job: BackgroundJob) -> dict[str, Any]:
    pref = preferences_store.get_or_create_preferences(session, owner_id=job.user_id)
    cutoff = datetime.now(UTC) - timedelta(days=pref.retention_days)
    approved_task_ids = select(TaskApproval.task_id)
    pr_task_ids = select(ContributionPullRequest.task_id)
    deleted_tasks = (
        session.execute(
            delete(ContributionTask).where(
                owned_by(ContributionTask, job.user_id),
                ContributionTask.state.in_(list(TERMINAL_STATES)),
                ContributionTask.updated_at < cutoff,
                ContributionTask.id.not_in(approved_task_ids),
                ContributionTask.id.not_in(pr_task_ids),
            )
        ).rowcount
        or 0
    )
    referenced_context_ids = select(ContributionTask.context_id).where(
        ContributionTask.context_id.is_not(None)
    )
    deleted_contexts = (
        session.execute(
            delete(RepoContext).where(
                owned_by(RepoContext, job.user_id),
                RepoContext.updated_at < cutoff,
                RepoContext.id.not_in(referenced_context_ids),
            )
        ).rowcount
        or 0
    )
    session.commit()
    return {
        "retention_days": pref.retention_days,
        "deleted_tasks": int(deleted_tasks),
        "deleted_contexts": int(deleted_contexts),
    }


async def run_worker_once(
    *,
    session: Session,
    settings: Settings,
    github_client: GitHubClient | None = None,
    worker_id: str | None = None,
    owner_id: Any = None,
    filter_owner: bool = False,
) -> BackgroundJob | None:
    wid = worker_id or f"worker-{socket.gethostname()}"
    job = claim_next_job(
        session,
        worker_id=wid,
        owner_id=owner_id,
        filter_owner=filter_owner,
    )
    if job is None:
        return None
    return await execute_claimed_job(session, job, settings=settings, github_client=github_client)


async def worker_loop(poll_interval: float | None = None) -> None:  # pragma: no cover
    settings = load_settings()
    if poll_interval is None:
        poll_interval = float(os.getenv("WORKER_POLL_INTERVAL_SECONDS", "5"))
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL must be configured to run the Stage 8 background worker.")
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        while True:
            with session_factory() as session:
                ran = await run_worker_once(session=session, settings=settings, github_client=None)
            if ran is None:
                await asyncio.sleep(poll_interval)
    finally:
        engine.dispose()


if __name__ == "__main__":  # pragma: no cover
    logging.basicConfig(level=logging.INFO)
    asyncio.run(worker_loop())
