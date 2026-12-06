"""Routes for Stage 6 human review, approval, rejection, and revision decisions."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app import review_service, task_store
from app.auth import (
    OpportunityOwner,
    auth_common_responses,
    get_opportunity_owner,
    get_settings,
)
from app.db import get_db_session
from app.routes.tasks import _to_detail
from app.schemas import (
    ErrorResponse,
    TaskApprovalRequest,
    TaskApprovalResponse,
    TaskDecisionRequest,
    TaskDetailResponse,
)
from app.workflow_orchestrator import (
    WorkflowConflictError,
    get_workflow,
    resume_workflow,
)

router = APIRouter(prefix="/api/v1/tasks", tags=["reviews"])

NOT_FOUND_DETAIL = "Contribution task not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]
COMMON_RESPONSES = auth_common_responses(ErrorResponse)


@router.get(
    "/{task_id}/approvals",
    response_model=list[TaskApprovalResponse],
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def list_approvals(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
) -> list[TaskApprovalResponse]:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    rows = review_service.list_task_approvals(session, task_id)
    return [TaskApprovalResponse.model_validate(row) for row in rows]


@router.post(
    "/{task_id}/approve",
    response_model=TaskDetailResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
def approve_task(
    task_id: uuid.UUID,
    payload: TaskApprovalRequest,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    try:
        review_service.approve_task_patch(
            session,
            task=task,
            owner_id=owner.user_id,
            payload=payload,
        )
        workflow = get_workflow(session, task_id=task.id, owner_id=owner.user_id)
        if (
            workflow is not None
            # In FREE_MODE the approval is kept and the workflow stays paused.
            and get_settings(request).execution_mode == "AI_MODE"
            and workflow.status == "paused"
            and workflow.current_stage == "Submit PR"
            and workflow.autonomy_policy == "review_before_submit"
        ):
            try:
                resume_workflow(session, workflow)
            except WorkflowConflictError:
                pass
    except review_service.ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except review_service.ApprovalPolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    session.refresh(task)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/reject",
    response_model=TaskDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def reject_task(
    task_id: uuid.UUID,
    payload: TaskDecisionRequest,
    session: DbSession,
    owner: Owner,
) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    try:
        review_service.record_negative_decision(
            session,
            task=task,
            owner_id=owner.user_id,
            decision="rejected",
            comment=payload.comment,
        )
    except review_service.ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    session.refresh(task)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/revise",
    response_model=TaskDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def request_revision(
    task_id: uuid.UUID,
    payload: TaskDecisionRequest,
    session: DbSession,
    owner: Owner,
) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    try:
        review_service.record_negative_decision(
            session,
            task=task,
            owner_id=owner.user_id,
            decision="revision_requested",
            comment=payload.comment,
        )
    except review_service.ApprovalConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    session.refresh(task)
    return _to_detail(session, task)
