"""Routes for Stage 7 auditable draft PR creation and outcome/CI synchronization."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import github_pr_service, task_store
from app.auth import OpportunityOwner, auth_common_responses, get_opportunity_owner, get_settings
from app.db import get_db_session
from app.github_client import GitHubAPIError, GitHubClient
from app.routes.auth import get_token_cipher
from app.routes.github import get_github_client
from app.schemas import (
    CreatePullRequestRequest,
    ErrorResponse,
    PullRequestListResponse,
    PullRequestResponse,
)

router = APIRouter(tags=["contributions"])

NOT_FOUND_TASK = "Contribution task not found."
NOT_FOUND_PR = "Pull request record not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]
COMMON_RESPONSES = auth_common_responses(ErrorResponse)


def _build_write_client(
    request: Request,
    *,
    session: Session,
    owner: OpportunityOwner,
) -> GitHubClient:
    settings = get_settings(request)
    cipher = getattr(request.app.state, "token_cipher", None)
    if cipher is None and settings.auth.token_encryption_keys:
        cipher = get_token_cipher(request)
    token = github_pr_service.resolve_user_write_token(
        session,
        owner_id=owner.user_id,
        settings=settings,
        cipher=cipher,
    )
    http_client = getattr(request.app.state, "http_client", None)
    return GitHubClient(
        http_client=http_client,
        api_url=settings.github_api_url,
        token=token,
        timeout_seconds=settings.github_timeout_seconds,
    )


@router.post(
    "/api/v1/tasks/{task_id}/pull-request",
    status_code=status.HTTP_201_CREATED,
    response_model=PullRequestResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
async def create_task_pull_request(
    task_id: uuid.UUID,
    payload: CreatePullRequestRequest,
    session: DbSession,
    owner: Owner,
    request: Request,
    response: Response,
) -> PullRequestResponse | JSONResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_TASK)

    existing_pr = github_pr_service.get_pull_request_for_task(
        session, task.id, owner_id=owner.user_id
    )
    if existing_pr is not None:
        # Idempotent replay: return the one already-created PR instead of asking
        # for approval again or attempting another fork/branch/PR write.
        response.status_code = status.HTTP_200_OK
        return PullRequestResponse.model_validate(existing_pr)

    if task.state != "approved":
        raise HTTPException(
            status_code=409,
            detail=f"A validated, policy-authorized approval is required before GitHub writes (state: '{task.state}').",
        )

    try:
        client = _build_write_client(request, session=session, owner=owner)
    except github_pr_service.GitHubWriteAuthError as exc:
        raise HTTPException(status_code=401 if owner.user_id else 503, detail=str(exc)) from exc

    try:
        pr_record = await github_pr_service.create_draft_pull_request(
            session,
            task=task,
            owner_id=owner.user_id,
            payload=payload,
            client=client,
        )
    except github_pr_service.DuplicatePullRequestError as exc:
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc), "existing_id": str(exc.existing.id)},
        )
    except github_pr_service.ApprovalRequiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except github_pr_service.SubmissionInProgressError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GitHubAPIError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail, headers=headers
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return PullRequestResponse.model_validate(pr_record)


@router.get(
    "/api/v1/pull-requests",
    response_model=PullRequestListResponse,
    responses=COMMON_RESPONSES,
)
def list_contributions(
    session: DbSession,
    owner: Owner,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> PullRequestListResponse:
    total, items = github_pr_service.list_pull_requests(
        session, owner_id=owner.user_id, page=page, per_page=per_page
    )
    return PullRequestListResponse(
        total_count=total,
        page=page,
        per_page=per_page,
        items=[PullRequestResponse.model_validate(item) for item in items],
    )


@router.post(
    "/api/v1/pull-requests/{pr_id}/sync",
    response_model=PullRequestResponse,
    responses={
        404: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
async def sync_pull_request(
    pr_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    client: Annotated[GitHubClient, Depends(get_github_client)],
) -> PullRequestResponse:
    from sqlalchemy import select

    from app.auth import owned_by
    from app.models import ContributionPullRequest

    pr_record = session.scalars(
        select(ContributionPullRequest).where(
            ContributionPullRequest.id == pr_id,
            owned_by(ContributionPullRequest, owner.user_id),
        )
    ).one_or_none()
    if pr_record is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_PR)

    task = task_store.get_task(session, pr_record.task_id, owner_id=owner.user_id)
    try:
        return await github_pr_service.sync_pull_request_status(
            session,
            pr_record=pr_record,
            task=task,
            owner_id=owner.user_id,
            client=client,
        )
    except GitHubAPIError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise HTTPException(
            status_code=exc.status_code, detail=exc.detail, headers=headers
        ) from exc
