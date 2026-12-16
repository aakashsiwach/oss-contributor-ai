"""Routes for Stage 8 PostgreSQL-backed background jobs, scheduling, and cancellation."""

import hmac
import logging
import os
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import job_queue, preferences_store, worker, workflow_orchestrator
from app.agent_profile_store import get_ready_agent_profile
from app.auth import OpportunityOwner, auth_common_responses, get_opportunity_owner, get_settings
from app.db import get_db_session
from app.discovery_scheduler import enqueue_due_discovery_jobs
from app.ci_health_scheduler import enqueue_due_ci_health_jobs
from app.github_actions_oidc import (
    GitHubActionsOIDCError,
    verify_github_actions_oidc_token,
)
from app.github_client import GitHubClient
from app.models import BackgroundJob
from app.pr_tracking_scheduler import enqueue_due_pr_status_sync_jobs
from app.routes.github import get_github_client
from app.schemas import (
    BackgroundJobCreate,
    BackgroundJobListResponse,
    BackgroundJobResponse,
    DiscoveryQueueRequest,
    ErrorResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/jobs", tags=["jobs"])

NOT_FOUND_DETAIL = "Background job not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]
COMMON_RESPONSES = auth_common_responses(ErrorResponse)


@router.post(
    "/activate",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=BackgroundJobResponse,
    responses={409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def activate_autonomous_workflow(
    session: DbSession,
    owner: Owner,
    request: Request,
) -> BackgroundJobResponse:
    """Activate one initial autonomous discovery run after verified setup.

    The stable per-user idempotency key makes this safe to call on every
    authenticated dashboard load. The first activation also enables recurring
    discovery and automatic best-candidate handoff using the user's saved cron
    expression and existing budgets/preferences.
    """
    if owner.user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Sign in with GitHub before activating autonomous discovery.",
        )
    if get_settings(request).execution_mode != "AI_MODE":
        raise HTTPException(
            status_code=409,
            detail="Agent-driven discovery is disabled in FREE_MODE. Enable AI_MODE to opt in.",
        )

    idempotency_key = f"initial-autonomous-discovery:{owner.user_id}"
    existing = session.scalars(
        select(BackgroundJob).where(
            BackgroundJob.idempotency_key == idempotency_key,
            BackgroundJob.user_id == owner.user_id,
        )
    ).one_or_none()
    if existing is not None:
        return BackgroundJobResponse.model_validate(existing)

    profile = get_ready_agent_profile(session, user_id=owner.user_id, role="coding")
    if profile is None:
        raise HTTPException(
            status_code=409,
            detail="GitHub write access and a currently validated Coding agent are required before autonomous discovery.",
        )
    required_tools = {"repository.read", "sandbox.write"}
    missing_tools = required_tools.difference(profile.allowed_tools)
    if missing_tools:
        raise HTTPException(
            status_code=409,
            detail=f"The Coding agent is missing required tools: {', '.join(sorted(missing_tools))}.",
        )

    preferences = preferences_store.get_or_create_preferences(session, owner_id=owner.user_id)
    preferences.schedule_enabled = True
    preferences.autonomous_workflow_enabled = True
    session.commit()
    session.refresh(preferences)

    try:
        job, _ = job_queue.enqueue_job(
            session,
            owner_id=owner.user_id,
            job_type="autonomous_discovery",
            payload={"trigger": "setup_complete"},
            idempotency_key=idempotency_key,
            max_attempts=3,
        )
    except IntegrityError:
        session.rollback()
        job = session.scalars(
            select(BackgroundJob).where(
                BackgroundJob.idempotency_key == idempotency_key,
                BackgroundJob.user_id == owner.user_id,
            )
        ).one_or_none()
        if job is None:
            raise
    return BackgroundJobResponse.model_validate(job)


@router.post("/worker-tick")
async def run_worker_tick(
    request: Request,
    session: DbSession,
) -> dict[str, object]:
    """Drain a bounded batch of durable queue jobs for a trusted scheduler.

    PostgreSQL remains the durable queue. Every job still passes through the same
    lease, ownership, retry, and contribution-policy checks as the long-running
    worker. The batch limit is configurable to let operators tune throughput
    without allowing a single scheduler request to monopolize the API process.
    """
    settings = get_settings(request)
    expected = settings.worker_trigger_token
    supplied = request.headers.get("authorization", "")
    prefix = "Bearer "
    if not supplied.startswith(prefix):
        raise HTTPException(status_code=401, detail="Invalid worker scheduler credentials.")

    bearer_token = supplied[len(prefix) :]
    authorized = bool(expected) and hmac.compare_digest(bearer_token, expected)
    if not authorized:
        # Avoid a network lookup for plainly malformed/ordinary passwords. Only a JWT
        # may be presented as the short-lived GitHub Actions OIDC identity.
        if bearer_token.count(".") != 2:
            raise HTTPException(status_code=401, detail="Invalid worker scheduler credentials.")
        http_client = getattr(request.app.state, "http_client", None)
        if http_client is None:
            raise HTTPException(status_code=401, detail="Invalid worker scheduler credentials.")
        try:
            await verify_github_actions_oidc_token(
                bearer_token,
                http_client=http_client,
            )
        except GitHubActionsOIDCError:
            logger.warning("Worker tick rejected an untrusted GitHub Actions identity.")
            raise HTTPException(
                status_code=401,
                detail="Invalid worker scheduler credentials.",
            ) from None

    try:
        # The scheduler tick is the production worker, so it also runs the supervisor
        # that heals workflows stranded without a live dispatch job.
        recovered = workflow_orchestrator.recover_stalled_workflows(session)
    except Exception:  # supervision must never block draining the queue
        session.rollback()
        logger.exception("Stalled-workflow supervision failed during worker tick")
        recovered = []
    scheduled = enqueue_due_discovery_jobs(session)
    tracked = enqueue_due_pr_status_sync_jobs(session)
    ci_health = enqueue_due_ci_health_jobs(session)
    try:
        batch_limit = int(os.getenv("WORKER_TICK_MAX_JOBS", "5"))
    except ValueError:
        batch_limit = 5
    batch_limit = min(max(batch_limit, 1), 20)

    processed: list[dict[str, object]] = []
    for _ in range(batch_limit):
        ran = await worker.run_worker_once(
            session=session,
            settings=settings,
            github_client=None,
        )
        if ran is None:
            break
        processed.append(
            {
                "id": str(ran.id),
                "type": ran.job_type,
                "status": ran.status,
                "attempts": ran.attempts,
            }
        )

    last_status = processed[-1]["status"] if processed else "idle"
    return {
        "status": last_status,
        "processed_count": len(processed),
        "batch_limit": batch_limit,
        "scheduled_jobs_enqueued": len(scheduled),
        "tracking_jobs_enqueued": len(tracked),
        "ci_health_jobs_enqueued": len(ci_health),
        "recovered_workflows": len(recovered),
        "jobs": processed,
        # Keep the former single-job field during the API transition.
        "job": processed[-1] if processed else None,
    }


@router.get("", response_model=BackgroundJobListResponse, responses=COMMON_RESPONSES)
def list_jobs(
    session: DbSession,
    owner: Owner,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> BackgroundJobListResponse:
    total, items = job_queue.list_jobs(
        session, owner_id=owner.user_id, page=page, per_page=per_page
    )
    return BackgroundJobListResponse(
        total_count=total,
        page=page,
        per_page=per_page,
        items=[BackgroundJobResponse.model_validate(item) for item in items],
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=BackgroundJobResponse,
    responses=COMMON_RESPONSES,
)
def enqueue_job(
    payload: BackgroundJobCreate,
    session: DbSession,
    owner: Owner,
    response: Response,
) -> BackgroundJobResponse:
    job, created = job_queue.enqueue_job(
        session,
        owner_id=owner.user_id,
        job_type=payload.job_type,
        payload=payload.payload,
        idempotency_key=payload.idempotency_key,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return BackgroundJobResponse.model_validate(job)


@router.post(
    "/discovery",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=BackgroundJobResponse,
    responses={409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def enqueue_discovery_workflow(
    payload: DiscoveryQueueRequest,
    session: DbSession,
    owner: Owner,
) -> BackgroundJobResponse:
    """Queue a user-scoped scan and bounded automatic contribution handoff."""
    if owner.user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Sign in with GitHub before queueing autonomous discovery.",
        )
    profile = get_ready_agent_profile(session, user_id=owner.user_id, role="coding")
    if profile is None:
        raise HTTPException(
            status_code=409,
            detail="Complete GitHub authorization and validate the Coding agent before queueing contributions.",
        )
    if "repository.read" not in profile.allowed_tools:
        raise HTTPException(
            status_code=409,
            detail="The Coding agent profile must allow repository.read before queueing contributions.",
        )

    job, _ = job_queue.enqueue_job(
        session,
        owner_id=owner.user_id,
        job_type="scheduled_discovery",
        payload=payload.model_dump(mode="json"),
        idempotency_key=f"discovery-handoff:{owner.user_id}:{uuid.uuid4().hex}",
        max_attempts=3,
    )
    return BackgroundJobResponse.model_validate(job)


@router.post(
    "/run-next",
    response_model=BackgroundJobResponse | None,
    responses=COMMON_RESPONSES,
)
async def run_next_job(
    session: DbSession,
    owner: Owner,
    request: Request,
    client: Annotated[GitHubClient, Depends(get_github_client)],
) -> BackgroundJobResponse | None:
    """Process one queued job immediately (handy for single-instance runs without separate worker)."""
    settings = get_settings(request)
    # The authenticated dashboard can safely drain its own durable queue while
    # open. Also check the user's UTC schedule here so recurring discovery does
    # not depend on a separate always-on worker being available.
    if owner.user_id is not None:
        enqueue_due_discovery_jobs(session, owner_id=owner.user_id)
        enqueue_due_ci_health_jobs(session, owner_id=owner.user_id)
    ran = await worker.run_worker_once(
        session=session,
        settings=settings,
        github_client=client,
        owner_id=owner.user_id,
        filter_owner=True,
    )
    if ran is None:
        return None
    return BackgroundJobResponse.model_validate(ran)


@router.post(
    "/{job_id}/cancel",
    response_model=BackgroundJobResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def cancel_job(
    job_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
) -> BackgroundJobResponse:
    try:
        job = job_queue.cancel_job(session, job_id=job_id, owner_id=owner.user_id)
    except job_queue.JobStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if job is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return BackgroundJobResponse.model_validate(job)
