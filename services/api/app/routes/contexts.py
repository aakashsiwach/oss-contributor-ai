"""Routes for Stage 2 repository inspection and Stage 3 dependency findings."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.orm import Session

from app import context_store
from app.auth import OpportunityOwner, get_opportunity_owner
from app.db import get_db_session
from app.github_client import GitHubAPIError, GitHubClient
from app.repo_inspector import inspect_repository
from app.routes.github import get_github_client
from app.schemas import (
    ContextCreate,
    ErrorResponse,
    RepoContextListResponse,
    RepoContextResponse,
)

router = APIRouter(prefix="/api/v1/contexts", tags=["contexts"])

NOT_FOUND_DETAIL = "Repository context bundle not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]

COMMON_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Sign-in required (AUTH_REQUIRED=true)"},
    403: {"model": ErrorResponse, "description": "CSRF check failed (AUTH_REQUIRED=true)"},
    503: {"model": ErrorResponse},
}


def _location(request: Request, context_id: uuid.UUID) -> str:
    return request.url_for("get_context", context_id=str(context_id)).path


@router.get(
    "",
    response_model=RepoContextListResponse,
    responses=COMMON_RESPONSES,
)
def list_contexts(
    session: DbSession,
    owner: Owner,
    repository_full_name: Annotated[str | None, Query(max_length=150)] = None,
    opportunity_id: Annotated[uuid.UUID | None, Query()] = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> RepoContextListResponse:
    total, items = context_store.list_repo_contexts(
        session,
        owner_id=owner.user_id,
        repository_full_name=repository_full_name,
        opportunity_id=opportunity_id,
        page=page,
        per_page=per_page,
    )
    return RepoContextListResponse(
        total_count=total,
        page=page,
        per_page=per_page,
        items=[RepoContextResponse.model_validate(item) for item in items],
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=RepoContextResponse,
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
async def create_context(
    payload: ContextCreate,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    session: DbSession,
    owner: Owner,
    request: Request,
    response: Response,
) -> RepoContextResponse:
    owner_name, repo = payload.repository_full_name.split("/", 1)
    try:
        inspected = await inspect_repository(
            owner_name,
            repo,
            client,
            ref=payload.ref,
        )
    except GitHubAPIError as exc:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers=headers,
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    try:
        record = context_store.create_repo_context(
            session,
            opportunity_id=payload.opportunity_id,
            inspected=inspected,
            owner_id=owner.user_id,
        )
    except context_store.MissingOpportunityError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    response.headers["Location"] = _location(request, record.id)
    return RepoContextResponse.model_validate(record)


@router.get(
    "/{context_id}",
    name="get_context",
    response_model=RepoContextResponse,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def get_context(context_id: uuid.UUID, session: DbSession, owner: Owner) -> RepoContextResponse:
    record = context_store.get_repo_context(session, context_id, owner_id=owner.user_id)
    if record is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return RepoContextResponse.model_validate(record)


@router.delete(
    "/{context_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def delete_context(context_id: uuid.UUID, session: DbSession, owner: Owner) -> Response:
    if not context_store.delete_repo_context(session, context_id, owner_id=owner.user_id):
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
