"""Routes for inspecting and destroying Stage 5 disposable sandbox workspaces."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app import sandbox_manager
from app.auth import OpportunityOwner, get_opportunity_owner, get_settings
from app.coding_agent import SandboxUnavailableError
from app.db import get_db_session
from app.schemas import (
    ErrorResponse,
    SandboxWorkspaceListResponse,
    SandboxWorkspaceResponse,
)

router = APIRouter(prefix="/api/v1/sandbox/workspaces", tags=["sandbox"])

NOT_FOUND_DETAIL = "Sandbox workspace not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]

COMMON_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Sign-in required (AUTH_REQUIRED=true)"},
    403: {"model": ErrorResponse, "description": "CSRF check failed (AUTH_REQUIRED=true)"},
    503: {"model": ErrorResponse},
}


@router.get("", response_model=SandboxWorkspaceListResponse, responses=COMMON_RESPONSES)
def list_workspaces(
    session: DbSession,
    owner: Owner,
    task_id: Annotated[uuid.UUID | None, Query()] = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> SandboxWorkspaceListResponse:
    total, items = sandbox_manager.list_workspaces(
        session,
        owner_id=owner.user_id,
        task_id=task_id,
        page=page,
        per_page=per_page,
    )
    return SandboxWorkspaceListResponse(
        total_count=total,
        page=page,
        per_page=per_page,
        items=[SandboxWorkspaceResponse.model_validate(item) for item in items],
    )


@router.get(
    "/{workspace_id}",
    response_model=SandboxWorkspaceResponse,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def get_workspace(
    workspace_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
) -> SandboxWorkspaceResponse:
    ws = sandbox_manager.get_workspace(session, workspace_id, owner_id=owner.user_id)
    if ws is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return SandboxWorkspaceResponse.model_validate(ws)


@router.post(
    "/{workspace_id}/destroy",
    response_model=SandboxWorkspaceResponse,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
async def destroy_workspace(
    workspace_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> SandboxWorkspaceResponse:
    ws = sandbox_manager.get_workspace(session, workspace_id, owner_id=owner.user_id)
    if ws is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    if ws.cleanup_status == "cleaned":
        return SandboxWorkspaceResponse.model_validate(ws)

    settings = get_settings(request)
    http_client = getattr(request.app.state, "http_client", None)
    try:
        runner = sandbox_manager.SandboxRunnerClient(settings.sandbox, http_client=http_client)
        out = await runner.destroy_workspace(workspace_id)
        cleaned = bool(out.get("cleanup_verified", True))
    except SandboxUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    updated = sandbox_manager.finalize_workspace_record(
        session,
        ws,
        status="destroyed",
        cleanup_verified=cleaned,
        exit_code=ws.exit_code,
        resource_usage=ws.resource_usage,
        logs_excerpt=ws.logs_excerpt or "",
    )
    return SandboxWorkspaceResponse.model_validate(updated)
