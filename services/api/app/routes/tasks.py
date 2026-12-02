"""Routes for Stage 4 bounded contribution task lifecycle and AI planning."""

import uuid
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import context_store, github_pr_service, review_service, task_store
from app.auth import (
    OpportunityOwner,
    auth_common_responses,
    get_opportunity_owner,
    get_settings,
)
from app.coding_agent import (
    CodingAgentTaskInput,
    SandboxUnavailableError,
    ScopeViolationError,
    parse_and_validate_patch,
    select_coding_agent,
)
from app.config import ModelSettings
from app.crypto import TokenCipher
from app.db import get_db_session
from app.github_client import GitHubAPIError, GitHubClient
from app.model_router import FallbackModelProvider, load_user_model_targets
from app.qualifier import qualify_github_target
from app.routes.github import get_github_client
from app.sandbox_quota import SandboxQuotaExceededError, enforce_sandbox_quota
from app.schemas import (
    ErrorResponse,
    ExecutionBudget,
    PullRequestResponse,
    RepoContextResponse,
    StructuredTaskPlan,
    TaskApprovalResponse,
    TaskAuditEventResponse,
    TaskCreate,
    TaskDetailResponse,
    TaskExecuteRequest,
    TaskListResponse,
    TaskPlanRequest,
    TaskResponse,
    TaskScopeControls,
    TaskState,
)
from app.task_lifecycle import (
    InvalidStateTransitionError,
    actor_label,
    record_audit_event,
    transition_task_state,
)
from app.task_planner import (
    PlannerConfigError,
    generate_bounded_task_plan,
    sanitize_repo_paths,
)
from app.validation_engine import validate_task_patch

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])

NOT_FOUND_DETAIL = "Contribution task not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]

COMMON_RESPONSES = auth_common_responses(ErrorResponse)


def _location(request: Request, task_id: uuid.UUID) -> str:
    return request.url_for("get_task", task_id=str(task_id)).path


def _to_detail(session: Session, task) -> TaskDetailResponse:  # type: ignore[no-untyped-def]
    events = task_store.list_task_audit_events(session, task.id)
    approvals = review_service.list_task_approvals(session, task.id)
    pr_row = github_pr_service.get_pull_request_for_task(session, task.id, owner_id=task.user_id)
    base = TaskResponse.model_validate(task)
    return TaskDetailResponse(
        **base.model_dump(),
        audit_events=[TaskAuditEventResponse.model_validate(ev) for ev in events],
        approvals=[TaskApprovalResponse.model_validate(ap) for ap in approvals],
        pull_request=PullRequestResponse.model_validate(pr_row) if pr_row is not None else None,
    )


@router.get("", response_model=TaskListResponse, responses=COMMON_RESPONSES)
def list_tasks(
    session: DbSession,
    owner: Owner,
    state: Annotated[TaskState | None, Query()] = None,
    repository_full_name: Annotated[str | None, Query(max_length=150)] = None,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 20,
) -> TaskListResponse:
    total, items = task_store.list_tasks(
        session,
        owner_id=owner.user_id,
        state=state,
        repository_full_name=repository_full_name,
        page=page,
        per_page=per_page,
    )
    return TaskListResponse(
        total_count=total,
        page=page,
        per_page=per_page,
        items=[TaskResponse.model_validate(item) for item in items],
    )


# The rest of this module remains byte-for-byte the existing task lifecycle routes.
