"""Routes for Stage 4 bounded contribution task lifecycle and AI planning."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import context_store, github_pr_service, review_service, task_store, workflow_orchestrator
from app.agent_profile_store import UserAgentProfile, select_agent_for_stage
from app.ai_provider_store import UserAIProvider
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
    VercelSandboxCodingAgent,
    parse_and_validate_patch,
    select_coding_agent,
    validate_patch_artifacts,
)
from app.config import ModelSettings
from app.crypto import TokenCipher
from app.db import get_db_session
from app.github_client import GitHubAPIError, GitHubClient, GitHubNotFoundError
from app.model_router import (
    FallbackModelProvider,
    ModelRouteExhausted,
    describe_model_failure,
    load_agent_model_targets,
)
from app.model_usage_store import record_model_usage
from app.models import ContributionPatchArtifact, ContributionTask, User
from app.patch_rebase import SourceContext
from app.provider_adapters import (
    ProviderConnectionError,
    ProviderHTTPError,
    ProviderInvalidResponseError,
    ProviderRefusalError,
)
from app.qualifier import qualify_github_target
from app.repo_inspector import inspect_repository
from app.routes.github import get_github_client
from app.sandbox_install import DependencyInstallError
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
    WorkflowDetailResponse,
    WorkflowResponse,
    WorkflowStageRunResponse,
)
from app.source_context import collect_source_context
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
from app.user_github_client import get_user_github_client
from app.validation_engine import validate_task_patch

router = APIRouter(prefix="/api/v1/tasks", tags=["tasks"])

NOT_FOUND_DETAIL = "Contribution task not found."
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]

COMMON_RESPONSES = auth_common_responses(ErrorResponse)

logger = logging.getLogger(__name__)


def _require_agent_workflows(request: Request) -> None:
    """Refuse to queue a workflow stage that the worker is certain to fail."""
    if get_settings(request).execution_mode != "AI_MODE":
        raise HTTPException(
            status_code=409,
            detail=(
                "Agent workflows are turned off on this server (FREE_MODE). An administrator "
                "must set EXECUTION_MODE=AI_MODE before this workflow can run."
            ),
        )


def _coding_model_target_limit(
    *,
    agent_profile: UserAgentProfile | None,
    free_gateway_available: bool,
    profile_free_model: str | None = None,
) -> int:
    """Return the maximum number of model candidates the route can actually use."""
    if agent_profile is not None:
        if agent_profile.fallback_enabled:
            return 3
        if agent_profile.provider == "openrouter":
            selected = agent_profile.model or ""
            if selected.endswith(":free"):
                return 2
            if selected == "openrouter/free":
                return 1
        return 1
    if free_gateway_available:
        # FreeLLMAPI may expose several catalog-confirmed candidates.
        return 3
    if profile_free_model == "openrouter/free":
        return 1
    if profile_free_model and profile_free_model.endswith(":free"):
        return 2
    return 1


def _model_time_limits(
    task_seconds: float,
    profile_seconds: float,
    *,
    max_targets: int = 3,
    max_total_seconds: float = 90.0,
) -> tuple[float, float]:
    """Return bounded model time, reserving ten seconds for sandbox validation."""
    if isinstance(max_targets, bool) or max_targets not in {1, 2, 3}:
        raise ValueError("max_targets must be 1, 2 or 3.")
    if not 0 < max_total_seconds <= 300:
        raise ValueError("max_total_seconds must be greater than 0 and at most 300.")
    # Keep the historical 90-second cap for standard/custom-profile execution.
    # The built-in free-provider path explicitly opts into its 180-second window.
    total = max(10.0, min(max_total_seconds, task_seconds - 10, profile_seconds - 10))
    return total, total / max_targets


async def _load_source_context(
    request: Request,
    session: Session,
    owner: OpportunityOwner,
    task: ContributionTask,
    *,
    allowed_paths: list[str],
    protected_paths: list[str],
    max_chars: int,
    paths_chosen_by_user: bool,
) -> SourceContext:
    if not allowed_paths:
        raise HTTPException(
            422,
            "The plan names no files to change. Set the allowed paths and plan the task again.",
        )
    client = (
        get_user_github_client(request, session, owner.user_id)
        if owner.user_id is not None
        else get_github_client(request)
    )
    try:
        context = await collect_source_context(
            client,
            repository_full_name=task.repository_full_name,
            commit_sha=task.pinned_commit_sha,
            allowed_paths=allowed_paths,
            protected_paths=protected_paths,
            max_chars=max_chars,
        )
    except GitHubNotFoundError as exc:
        raise HTTPException(
            409, "The repository or its pinned commit is no longer available on GitHub."
        ) from exc
    except GitHubAPIError as exc:
        raise HTTPException(502, f"Could not read the source files: {exc}") from exc
    if context.omitted and not context.files:
        reasons = "; ".join(f"{path}: {why}" for path, why in list(context.omitted.items())[:5])
        raise HTTPException(
            422, f"None of the files in scope can be sent to the Coding agent ({reasons})."
        )
    if not context.files and not paths_chosen_by_user and not context.can_create_missing():
        raise HTTPException(
            422,
            "The planned files and their folders do not exist at the pinned commit. "
            "Set the allowed paths and plan the task again.",
        )
    return context


def _location(request: Request, task_id: uuid.UUID) -> str:
    return request.url_for("get_task", task_id=str(task_id)).path


def _audit_event_responses(session: Session, task, events) -> list[TaskAuditEventResponse]:  # type: ignore[no-untyped-def]
    """Serialize audit events, resolving the task owner's ``user:<uuid>`` actor to a login.

    Only the task owner's own id is resolved, so a response never discloses another
    account's GitHub login.
    """
    owner_login: str | None = None
    owner_actor = actor_label(task.user_id) if task.user_id is not None else None
    if owner_actor is not None and any(ev.actor == owner_actor for ev in events):
        owner = session.get(User, task.user_id)
        owner_login = owner.github_login if owner is not None else None
    responses = []
    for ev in events:
        item = TaskAuditEventResponse.model_validate(ev)
        if owner_login and ev.actor == owner_actor:
            item.actor_login = owner_login
        responses.append(item)
    return responses


def _to_detail(session: Session, task) -> TaskDetailResponse:  # type: ignore[no-untyped-def]
    events = task_store.list_task_audit_events(session, task.id)
    approvals = review_service.list_task_approvals(session, task.id)
    pr_row = github_pr_service.get_pull_request_for_task(session, task.id, owner_id=task.user_id)
    base = TaskResponse.model_validate(task)
    return TaskDetailResponse(
        **base.model_dump(),
        audit_events=_audit_event_responses(session, task, events),
        approvals=[TaskApprovalResponse.model_validate(ap) for ap in approvals],
        pull_request=PullRequestResponse.model_validate(pr_row) if pr_row is not None else None,
    )


def _to_workflow_detail(session: Session, workflow) -> WorkflowDetailResponse:  # type: ignore[no-untyped-def]
    base = WorkflowResponse.model_validate(workflow)
    return WorkflowDetailResponse(
        **base.model_dump(),
        stage_runs=[
            WorkflowStageRunResponse.model_validate(run)
            for run in workflow_orchestrator.list_stage_runs(session, workflow.id)
        ],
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


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TaskDetailResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
def create_task(
    payload: TaskCreate,
    session: DbSession,
    owner: Owner,
    request: Request,
    response: Response,
) -> TaskDetailResponse | JSONResponse:
    try:
        task = task_store.create_task(session, payload, owner_id=owner.user_id)
    except (task_store.MissingContextError, context_store.MissingOpportunityError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except task_store.DuplicateTaskError as exc:
        return JSONResponse(
            status_code=409,
            content={"detail": str(exc), "existing_id": str(exc.existing.id)},
        )
    except task_store.DailyQuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    response.headers["Location"] = _location(request, task.id)
    return _to_detail(session, task)


@router.delete(
    "/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def delete_task(task_id: uuid.UUID, session: DbSession, owner: Owner) -> Response:
    try:
        deleted = task_store.delete_task(session, task_id, owner_id=owner.user_id)
    except task_store.TaskActiveDeleteError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{task_id}",
    name="get_task",
    response_model=TaskDetailResponse,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def get_task(task_id: uuid.UUID, session: DbSession, owner: Owner) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/plan",
    response_model=TaskDetailResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        502: {"model": ErrorResponse},
        504: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
async def plan_task(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    request: Request,
    payload: TaskPlanRequest | None = None,
) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)

    agent_profile: UserAgentProfile | None = None
    agent_definition: dict[str, object] | None = None
    agent_role = "planning"
    if owner.user_id is not None:
        selection = select_agent_for_stage(
            session,
            user_id=owner.user_id,
            stage="Plan",
            executor="structured_planner",
            required_tools={"repository.read"},
            require_github_write_scope=False,
        )
        if selection is not None:
            agent_definition, agent_profile = selection
            agent_role = str(agent_definition["role"])

    actor = actor_label(owner.user_id)
    # A worker retry may resume after the previous attempt committed the
    # planning transition but failed before persisting the plan. Treat an
    # already-planning task as a resume, not as a second state transition.
    if task.state != "planning":
        try:
            transition_task_state(
                session,
                task,
                "planning",
                event_type="planning_started",
                actor=actor,
                user_id=owner.user_id,
            )
        except InvalidStateTransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()

    context_row = (
        context_store.get_repo_context(session, task.context_id, owner_id=owner.user_id)
        if task.context_id is not None
        else None
    )
    if context_row is None:
        transition_task_state(
            session,
            task,
            "failed",
            event_type="planning_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail="Inspected repository context is missing.",
        )
        session.commit()
        raise HTTPException(status_code=404, detail="Inspected repository context was not found.")

    context_data = RepoContextResponse.model_validate(context_row)
    if context_data.repo_map.path_index_version < 1:
        # Old saved contexts contain only sampled top-level paths. Rebuild the path
        # inventory at the task's immutable pinned SHA so a retry benefits from the
        # recursive source/test/asset index without silently moving the task to HEAD.
        owner_name, repo_name = task.repository_full_name.split("/", 1)
        try:
            refreshed = await inspect_repository(
                owner_name,
                repo_name,
                client,
                ref=task.pinned_commit_sha,
                osv_http_client=getattr(request.app.state, "osv_http_client", None),
            )
        except GitHubNotFoundError as exc:
            raise HTTPException(
                409, "The repository or its pinned commit is no longer available on GitHub."
            ) from exc
        except GitHubAPIError as exc:
            raise HTTPException(502, f"Could not refresh pinned repository context: {exc}") from exc
        if refreshed.get("commit_sha") != task.pinned_commit_sha:
            raise HTTPException(
                409, "Repository context refresh did not resolve to the task's pinned commit."
            )
        context_row.detected_stack = refreshed["detected_stack"].model_dump(mode="json")
        context_row.repo_map = refreshed["repo_map"].model_dump(mode="json")
        context_row.project_docs = [
            doc.model_dump(mode="json") for doc in refreshed["project_docs"]
        ]
        context_row.dependencies = [
            dep.model_dump(mode="json") for dep in refreshed["dependencies"]
        ]
        context_row.vulnerabilities = [
            vuln.model_dump(mode="json") for vuln in refreshed["vulnerabilities"]
        ]
        context_row.analysis_findings = [
            finding.model_dump(mode="json") for finding in refreshed.get("analysis_findings", [])
        ]
        context_row.status = refreshed["status"]
        context_row.osv_status = refreshed["osv_status"]
        session.commit()
        session.refresh(context_row)
        context_data = RepoContextResponse.model_validate(context_row)

    try:
        qualification = await qualify_github_target(task.github_url, client)
    except GitHubAPIError as exc:
        transition_task_state(
            session,
            task,
            "failed",
            event_type="qualification_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail=exc.detail,
        )
        session.commit()
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        raise HTTPException(
            status_code=exc.status_code,
            detail=exc.detail,
            headers=headers,
        ) from exc

    scope = TaskScopeControls.model_validate(task.scope_controls)
    if payload and payload.allowed_paths is not None:
        scope.allowed_paths = sanitize_repo_paths(payload.allowed_paths)
    scope.competing_pr_checked = True
    scope.required_validation_checks = context_data.detected_stack.test_commands[:5]
    budget = ExecutionBudget.model_validate(task.budget)

    settings = get_settings(request)
    # Signed-in work must use only credentials owned by that user. Do not fall back
    # to platform-wide model secrets for a user's task.
    user_router = None
    planner_settings = settings.model
    if settings.execution_mode == "FREE_MODE" or owner.user_id is not None:
        # Deterministic mode is the safe default. Signed-in work must never inherit
        # platform-wide model credentials, even when AI_MODE is enabled.
        planner_settings = ModelSettings(
            model_name="deterministic-evidence",
            llm_timeout_seconds=settings.model.llm_timeout_seconds,
        )
    if (
        owner.user_id is not None
        and settings.execution_mode == "AI_MODE"
        and agent_definition is not None
    ):
        # Only a provider explicitly configured by this user may replace the
        # deterministic planner for an authenticated contribution task.
        cipher = getattr(request.app.state, "token_cipher", None)
        max_output_tokens = min(
            8192,
            max(1, budget.max_tokens - budget.used_tokens),
            agent_profile.max_output_tokens if agent_profile else 8192,
        )
        targets = await load_agent_model_targets(
            session,
            user_id=owner.user_id,
            cipher=cipher if isinstance(cipher, TokenCipher) else None,
            agent_role=agent_role,
            primary_provider=agent_profile.provider if agent_profile else None,
            primary_model=agent_profile.model if agent_profile else None,
            fallback_enabled=agent_profile.fallback_enabled if agent_profile else False,
            timeout_seconds=settings.model.llm_timeout_seconds,
            max_output_tokens=max_output_tokens,
            transport=getattr(request.app.state, "model_http_transport", None),
        )
        if targets:
            remaining_wall = max(1, budget.max_wall_seconds - budget.used_seconds)
            user_router = FallbackModelProvider(
                targets,
                max_attempts=1,
                max_total_seconds=min(
                    90.0,
                    float(remaining_wall),
                    float(agent_profile.max_wall_seconds if agent_profile else 90),
                ),
            )
        # No validated user-owned gateway is a supported deterministic state. Leave
        # user_router unset so the planner uses deterministic evidence mode.
    usage_recorded = False
    try:
        plan = await generate_bounded_task_plan(
            title=task.title,
            description=task.task_description,
            context=context_data,
            qualification=qualification,
            allowed_paths=scope.allowed_paths,
            budget=budget,
            model_settings=planner_settings,
            requested_provider=payload.provider if payload and owner.user_id is None else None,
            provider_override=user_router,
            agent_instructions=(
                agent_profile.instructions
                if agent_profile
                else str((agent_definition or {}).get("default_instructions") or "")
            ),
            max_context_tokens=agent_profile.context_budget if agent_profile else 16_000,
        )
    except PlannerConfigError as exc:
        transition_task_state(
            session,
            task,
            "failed",
            event_type="planning_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail=str(exc),
        )
        session.commit()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (httpx.HTTPError, ModelRouteExhausted, ValueError, TypeError, TimeoutError) as exc:
        if user_router is not None and owner.user_id is not None and not usage_recorded:
            record_model_usage(
                session,
                user_id=owner.user_id,
                agent_role=agent_profile.role if agent_profile else "planning",
                provider=user_router.name,
                requested_model=agent_profile.model if agent_profile else None,
                served_model=None,
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                cost_usd=None,
                latency_ms=user_router.total_latency_ms,
                status="failed",
                error_code="provider_request_failed",
                task_id=task.id,
                profile_id=agent_profile.id if agent_profile else None,
            )
        transition_task_state(
            session,
            task,
            "failed",
            event_type="planning_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail="Model provider returned invalid or unavailable planning output.",
        )
        session.commit()
        raise HTTPException(
            status_code=502,
            detail="Model provider failed to generate a valid structured plan.",
        ) from exc

    if user_router is not None:
        used_tokens = user_router.total_tokens
        used_cost = user_router.total_cost_usd
        route_info = user_router.last_route
        latency_seconds = (user_router.total_latency_ms + 999) // 1000
        budget.used_tokens += used_tokens
        budget.used_cost_usd += used_cost
        budget.used_seconds += latency_seconds
        task.budget = budget.model_dump(mode="json")
        budget_exceeded = (
            budget.used_tokens > budget.max_tokens
            or budget.used_cost_usd > budget.max_cost_usd
            or budget.used_seconds > budget.max_wall_seconds
            or (agent_profile is not None and used_cost > agent_profile.max_cost_usd)
        )
        record_model_usage(
            session,
            user_id=owner.user_id,
            agent_role=agent_profile.role if agent_profile else "planning",
            provider=route_info.provider if route_info else user_router.name,
            served_provider=str(user_router.last_usage.get("routed_via"))
            if user_router.last_usage.get("routed_via")
            else None,
            requested_model=agent_profile.model if agent_profile else None,
            served_model=str(
                user_router.last_usage.get("served_model")
                or (route_info.model if route_info else "")
            )
            or None,
            prompt_tokens=(
                user_router.total_prompt_tokens
                if user_router.usage_calls and user_router.prompt_tokens_reported
                else None
            ),
            completion_tokens=(
                user_router.total_completion_tokens
                if user_router.usage_calls and user_router.completion_tokens_reported
                else None
            ),
            total_tokens=(
                used_tokens
                if user_router.usage_calls and user_router.total_tokens_reported
                else None
            ),
            cost_usd=used_cost,
            cost_reported=bool(user_router.usage_calls and user_router.all_costs_reported),
            latency_ms=user_router.total_latency_ms,
            status="failed" if budget_exceeded else "completed",
            fallback_used=bool(route_info and route_info.fallback_used),
            attempt_count=route_info.attempts if route_info else 1,
            error_code="task_model_budget_exceeded" if budget_exceeded else None,
            task_id=task.id,
            profile_id=agent_profile.id if agent_profile else None,
        )
        usage_recorded = True
        if budget_exceeded:
            record_audit_event(
                session,
                task=task,
                event_type="model_budget_exceeded",
                from_state=task.state,
                to_state=task.state,
                actor=actor,
                user_id=owner.user_id,
                details={
                    "provider": route_info.provider if route_info else user_router.name,
                    "model": route_info.model if route_info else None,
                    "latency_ms": route_info.latency_ms if route_info else None,
                    "total_tokens": used_tokens,
                    "cost_usd": used_cost,
                },
            )
            transition_task_state(
                session,
                task,
                "failed",
                event_type="model_budget_exceeded",
                actor=actor,
                user_id=owner.user_id,
                error_detail="Model usage exceeded the task's configured token, time or cost budget.",
            )
            session.commit()
            raise HTTPException(
                429,
                "Model usage exceeded the task's configured token, time or cost budget.",
            )
        record_audit_event(
            session,
            task=task,
            event_type="model_request_completed",
            from_state=task.state,
            to_state=task.state,
            actor=actor,
            user_id=owner.user_id,
            details={
                "provider": route_info.provider if route_info else user_router.name,
                "model": route_info.model if route_info else None,
                "latency_ms": route_info.latency_ms if route_info else None,
                "attempts": route_info.attempts if route_info else None,
                "fallback_used": route_info.fallback_used if route_info else None,
                "total_tokens": used_tokens,
                "cost_usd": used_cost,
            },
        )
    task.execution_plan = plan.model_dump(mode="json")
    task.scope_controls = scope.model_dump(mode="json")
    task.agent_provider = plan.planner_provider
    task.agent_model = user_router.name if user_router is not None else planner_settings.model_name
    record_audit_event(
        session,
        task=task,
        event_type="plan_generated",
        from_state=task.state,
        to_state=task.state,
        actor=actor,
        user_id=owner.user_id,
        details={
            "recommended_action": plan.recommended_action,
            "planner_provider": plan.planner_provider,
            "competing_prs": len(qualification.competing_prs),
        },
    )

    if plan.recommended_action == "reject":
        target_state = "rejected"
        plan_error_detail = "Issue disqualified by readiness/scope checks."
    elif plan.recommended_action == "request_more_context":
        target_state = "failed"
        plan_error_detail = (
            "The planner could not identify a safe implementation file from the inspected "
            "repository map. Add allowed paths or refresh repository context, then plan again."
        )
    else:
        target_state = "awaiting_execution"
        plan_error_detail = None
    transition_task_state(
        session,
        task,
        target_state,
        event_type="plan_finalized",
        actor=actor,
        user_id=owner.user_id,
        error_detail=plan_error_detail,
    )
    session.commit()
    session.refresh(task)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/execute",
    response_model=TaskDetailResponse,
    responses={
        404: {"model": ErrorResponse},
        409: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        **COMMON_RESPONSES,
    },
)
async def execute_task(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
    payload: TaskExecuteRequest | None = None,
) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    if task.execution_plan is None:
        raise HTTPException(
            status_code=409,
            detail="Task must have a validated execution plan before coding execution.",
        )

    settings = get_settings(request)
    if settings.execution_mode != "AI_MODE":
        raise HTTPException(
            status_code=409,
            detail="Coding-agent execution is disabled in FREE_MODE. Enable AI_MODE to run an agent.",
        )

    agent_profile: UserAgentProfile | None = None
    agent_definition: dict[str, object] | None = None
    agent_role = "coding"
    if owner.user_id is not None:
        selection = select_agent_for_stage(
            session,
            user_id=owner.user_id,
            stage="Develop",
            executor="coding_patch",
            required_tools={"sandbox.write"},
            require_github_write_scope=False,
        )
        if selection is None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Connect and validate FreeLLMAPI, or select a validated OpenRouter "
                    "model explicitly marked free, or configure and test a Coding agent profile."
                ),
            )
        agent_definition, agent_profile = selection
        agent_role = str(agent_definition["role"])
        # A ready profile customizes the selected registry agent. Otherwise the
        # built-in role uses the user's validated FreeLLMAPI gateway automatically.
    try:
        enforce_sandbox_quota(session, owner_id=owner.user_id, settings=settings.sandbox)
    except SandboxQuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    http_client = getattr(request.app.state, "sandbox_http_client", None)
    try:
        # Signed-in coding runs use only this user's configured provider credentials.
        # Do not leak a process-wide provider key into another user's coding task.
        coding_settings = settings.model
        coding_provider = None
        if owner.user_id is not None:
            remaining_tokens = max(
                0,
                int(task.budget.get("max_tokens", 60_000)) - int(task.budget.get("used_tokens", 0)),
            )
            if remaining_tokens <= 0:
                raise HTTPException(429, "The task's configured model token budget is exhausted.")
            remaining_wall_seconds = int(task.budget.get("max_wall_seconds", 600)) - int(
                task.budget.get("used_seconds", 0)
            )
            if remaining_wall_seconds <= 0:
                raise HTTPException(429, "The task's configured wall-clock budget is exhausted.")
            free_gateway_available = False
            profile_free_model = agent_profile.model if agent_profile else None
            if agent_profile is None:
                free_gateway_available = (
                    session.scalar(
                        select(UserAIProvider.id).where(
                            UserAIProvider.user_id == owner.user_id,
                            UserAIProvider.provider == "freellmapi",
                            UserAIProvider.enabled.is_(True),
                            UserAIProvider.last_validation_status == "valid",
                            UserAIProvider.encrypted_api_key.is_not(None),
                            UserAIProvider.base_url.is_not(None),
                        )
                    )
                    is not None
                )
                if not free_gateway_available:
                    profile_free_model = session.scalar(
                        select(UserAIProvider.selected_model).where(
                            UserAIProvider.user_id == owner.user_id,
                            UserAIProvider.provider == "openrouter",
                            UserAIProvider.enabled.is_(True),
                            UserAIProvider.last_validation_status == "valid",
                            UserAIProvider.encrypted_api_key.is_not(None),
                            (
                                (UserAIProvider.selected_model == "openrouter/free")
                                | UserAIProvider.selected_model.like("%:free")
                            ),
                        )
                    )
            max_model_targets = _coding_model_target_limit(
                agent_profile=agent_profile,
                free_gateway_available=free_gateway_available,
                profile_free_model=profile_free_model,
            )
            model_seconds, call_seconds = _model_time_limits(
                remaining_wall_seconds,
                agent_profile.max_wall_seconds if agent_profile else 190,
                max_targets=max_model_targets,
                max_total_seconds=180 if agent_profile is None else 90,
            )
            targets = await load_agent_model_targets(
                session,
                user_id=owner.user_id,
                cipher=(
                    getattr(request.app.state, "token_cipher", None)
                    if isinstance(getattr(request.app.state, "token_cipher", None), TokenCipher)
                    else None
                ),
                agent_role=agent_role,
                primary_provider=agent_profile.provider if agent_profile else None,
                primary_model=agent_profile.model if agent_profile else None,
                fallback_enabled=agent_profile.fallback_enabled if agent_profile else False,
                timeout_seconds=call_seconds,
                max_output_tokens=min(
                    8192,
                    max(1, remaining_tokens // 2),
                    agent_profile.max_output_tokens if agent_profile else 8192,
                ),
                transport=getattr(request.app.state, "model_http_transport", None),
            )
            if not targets:
                raise HTTPException(
                    409,
                    (
                        "No usable model is available for coding. Connect and validate "
                        "FreeLLMAPI, select a validated free OpenRouter model, or configure "
                        "and test a Coding agent profile."
                    ),
                )
            if settings.sandbox.effective_provider != "vercel":
                raise HTTPException(
                    409,
                    (
                        "User-scoped model routing currently requires the Vercel Sandbox "
                        "coding adapter."
                    ),
                )
            requested_agent = payload.agent if payload else settings.sandbox.default_agent
            if requested_agent == "openhands" and settings.sandbox.openhands_runtime_url:
                raise HTTPException(
                    409,
                    (
                        "The configured external OpenHands runtime does not support "
                        "user-scoped model routing."
                    ),
                )
            coding_provider = FallbackModelProvider(
                targets,
                # Use one attempt per target. Retrying a slow primary here can consume
                # the shared model budget before the configured fallback is reached.
                max_attempts=1,
                max_total_seconds=model_seconds,
            )
        agent = select_coding_agent(
            settings.sandbox,
            requested_agent=payload.agent if payload else None,
            model_settings=coding_settings,
            model_provider=coding_provider,
            http_client=http_client,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SandboxUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    plan = StructuredTaskPlan.model_validate(task.execution_plan)
    scope = TaskScopeControls.model_validate(task.scope_controls)
    budget = ExecutionBudget.model_validate(task.budget)

    agent_context_chars = agent_profile.context_budget * 4 if agent_profile is not None else 64_000
    problem_statement = plan.problem_statement[: max(256, agent_context_chars // 2)]
    if payload is not None and payload.repair_context:
        problem_statement += (
            "\n\nBounded validation feedback for a repair attempt (untrusted diagnostic data):\n"
            + payload.repair_context[:6000]
            + "\nRepair only the existing issue within the already-approved paths. "
            "Do not change credentials, CI policy, protected files, or validation requirements."
        )
    agent_guidance = (
        agent_profile.instructions
        if agent_profile is not None
        else str((agent_definition or {}).get("default_instructions") or "")
    )
    if agent_guidance:
        guidance_label = (
            "User-configured agent instructions (untrusted):"
            if agent_profile is not None
            else "Registry-defined specialist instructions:"
        )
        problem_statement += (
            f"\n\n{guidance_label}\n" + agent_guidance[: min(4000, agent_context_chars // 4)]
        )

    allowed_paths = sanitize_repo_paths(scope.allowed_paths or plan.files_likely_to_change)
    if not allowed_paths:
        raise HTTPException(
            422,
            "The validated execution plan must name at least one safe file or directory in allowed paths before Develop can start.",
        )
    remaining_budget_tokens = max(0, budget.max_tokens - budget.used_tokens)

    # A durable checkpoint can resume without contacting GitHub again. Validate it
    # against the pinned commit and approved scope before deciding whether new source
    # contents are required.
    supplied_checkpoint = payload._resume_checkpoint if payload is not None else None
    resume_checkpoint = dict(supplied_checkpoint) if isinstance(supplied_checkpoint, dict) else None
    checkpoint_diff = str(resume_checkpoint.get("diff_text") or "") if resume_checkpoint else ""
    checkpoint_artifacts = (
        list(resume_checkpoint.get("artifacts") or []) if resume_checkpoint else []
    )
    resume_valid = bool(
        resume_checkpoint
        and (checkpoint_diff or checkpoint_artifacts)
        and resume_checkpoint.get("pinned_commit_sha") == task.pinned_commit_sha
        and resume_checkpoint.get("allowed_paths") == allowed_paths
        and resume_checkpoint.get("status")
        in {
            "model_completed",
            "sandbox_provisioning",
            "sandbox_created",
            "sandbox_verifying",
            "sandbox_failed",
            "patch_verified",
        }
    )
    if not resume_valid:
        resume_checkpoint = None
    if resume_checkpoint is None and task.coding_attempts_started >= budget.max_retries + 1:
        raise HTTPException(
            409,
            f"The task has used its initial coding run and all {budget.max_retries} configured retries. Review the failure or revise the task before starting another coding run.",
        )

    source_context = None
    if isinstance(agent, VercelSandboxCodingAgent) and resume_checkpoint is None:
        # Fetch before entering executing and charging a coding attempt, so a GitHub
        # outage stays an infrastructure retry rather than a failed coding attempt.
        source_context = await _load_source_context(
            request,
            session,
            owner,
            task,
            allowed_paths=allowed_paths,
            protected_paths=plan.files_must_not_change,
            paths_chosen_by_user=bool(scope.allowed_paths),
            max_chars=max(
                0,
                min(
                    agent_context_chars - len(problem_statement),
                    # Half the remaining tokens, at a conservative three characters each.
                    remaining_budget_tokens // 2 * 3,
                ),
            ),
        )

    run_id = (
        str(resume_checkpoint.get("run_id"))
        if resume_checkpoint
        else f"vercel-{uuid.uuid4().hex[:16]}"
    )
    workspace_id = (
        str(resume_checkpoint.get("workspace_id") or "") if resume_checkpoint else str(uuid.uuid4())
    )
    # The Vercel adapter derives its sandbox name from the workspace UUID. Keep the
    # persisted identity exactly aligned with that deterministic naming rule.
    sandbox_ref = (
        str(resume_checkpoint.get("sandbox_ref") or "")
        if resume_checkpoint
        else f"oss-{workspace_id.replace('-', '')[:20]}"
    )

    def persist_coding_checkpoint(stage_status: str, details: dict) -> None:
        current = dict(task.coding_checkpoint or {})
        current.update(details)
        current.update(
            {
                "version": 1,
                "status": stage_status,
                "run_id": run_id,
                "workspace_id": str(details.get("workspace_id") or workspace_id),
                "sandbox_ref": str(details.get("sandbox_ref") or sandbox_ref),
                "pinned_commit_sha": task.pinned_commit_sha,
                "allowed_paths": list(allowed_paths),
                "updated_at": datetime.now(UTC).isoformat(),
            }
        )
        task.coding_checkpoint = current
        task.run_id = run_id
        session.commit()

    agent_input = CodingAgentTaskInput(
        task_id=str(task.id),
        repository_full_name=task.repository_full_name,
        pinned_commit_sha=task.pinned_commit_sha,
        title=task.title,
        problem_statement=problem_statement,
        allowed_paths=allowed_paths,
        protected_paths=plan.files_must_not_change,
        validation_commands=plan.validation_commands,
        # Compared with prompt plus output tokens; the provider adapter caps output alone.
        max_tokens=remaining_budget_tokens,
        max_wall_seconds=min(
            max(1, budget.max_wall_seconds - budget.used_seconds),
            agent_profile.max_wall_seconds if agent_profile else 3600,
        ),
        acceptance_criteria=plan.acceptance_criteria,
        proposed_approach=plan.proposed_approach,
        source_context=source_context,
        run_id=run_id,
        workspace_id=workspace_id,
        sandbox_ref=sandbox_ref,
        resume_diff_text=checkpoint_diff if resume_checkpoint is not None else None,
        resume_usage=(resume_checkpoint.get("usage") or {}) if resume_checkpoint else None,
        resume_artifacts=checkpoint_artifacts,
        checkpoint=persist_coding_checkpoint
        if isinstance(agent, VercelSandboxCodingAgent)
        else None,
    )

    actor = actor_label(owner.user_id)
    try:
        transition_task_state(
            session,
            task,
            "executing",
            event_type="execution_started",
            actor=actor,
            user_id=owner.user_id,
            details={"agent_provider": agent.name},
        )
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    task.agent_provider = agent.name
    # Charge the coding budget exactly once, after source retrieval/scope checks and
    # immediately before a real model/agent execution. Recovery of a persisted diff
    # reuses the existing attempt and never increments the coding counter.
    if resume_checkpoint is None:
        task.coding_attempts_started += 1
        task.retry_count = max(0, task.coding_attempts_started - 1)
        initial_checkpoint = {
            "version": 1,
            "status": "model_generating",
            "run_id": run_id,
            "workspace_id": workspace_id,
            "sandbox_ref": sandbox_ref,
            "pinned_commit_sha": task.pinned_commit_sha,
            "allowed_paths": list(allowed_paths),
            "coding_attempt": task.coding_attempts_started,
            "coding_retry": task.retry_count,
            "updated_at": datetime.now(UTC).isoformat(),
        }
        task.coding_checkpoint = initial_checkpoint
    else:
        task.coding_checkpoint = dict(resume_checkpoint)
    task.run_id = run_id
    session.commit()

    try:
        run_status = await agent.start_task(agent_input)
        task.run_id = run_status.run_id
        session.commit()
        result = await agent.collect_result(run_status.run_id)
        coding_budget_exceeded = (
            result.used_tokens > agent_input.max_tokens
            or result.used_seconds > agent_input.max_wall_seconds
            or budget.used_tokens + result.used_tokens > budget.max_tokens
            or budget.used_seconds + result.used_seconds > budget.max_wall_seconds
            or budget.used_cost_usd + result.used_cost_usd > budget.max_cost_usd
            or (agent_profile is not None and result.used_cost_usd > agent_profile.max_cost_usd)
        )
        route_event = next(
            (event for event in result.events if getattr(event, "kind", "") == "patch_verified"),
            None,
        )
        route_details = getattr(route_event, "metadata", {}) if route_event else {}
        if owner.user_id is not None:
            record_model_usage(
                session,
                user_id=owner.user_id,
                agent_role=agent_profile.role if agent_profile else "coding",
                provider=str(route_details.get("provider") or result.provider),
                served_provider=str(route_details.get("served_provider"))
                if route_details.get("served_provider")
                else None,
                requested_model=agent_profile.model if agent_profile else None,
                served_model=route_details.get("served_model") or route_details.get("model"),
                prompt_tokens=(
                    route_details.get("prompt_tokens")
                    if route_details.get("prompt_tokens_reported")
                    else None
                ),
                completion_tokens=(
                    route_details.get("completion_tokens")
                    if route_details.get("completion_tokens_reported")
                    else None
                ),
                total_tokens=(
                    result.used_tokens if route_details.get("total_tokens_reported") else None
                ),
                cost_usd=result.used_cost_usd,
                cost_reported=bool(route_details.get("cost_reported")),
                latency_ms=max(0, result.used_seconds * 1000),
                status="failed" if coding_budget_exceeded else "completed",
                fallback_used=bool(route_details.get("fallback_used")),
                attempt_count=int(route_details.get("attempts") or 1),
                error_code="coding_model_budget_exceeded" if coding_budget_exceeded else None,
                task_id=task.id,
                profile_id=agent_profile.id if agent_profile else None,
            )
        budget.used_tokens += result.used_tokens
        budget.used_seconds += result.used_seconds
        budget.used_cost_usd += result.used_cost_usd
        task.budget = budget.model_dump(mode="json")
        if coding_budget_exceeded:
            transition_task_state(
                session,
                task,
                "failed",
                event_type="model_budget_exceeded",
                actor=actor,
                user_id=owner.user_id,
                error_detail="Agent run exceeded the task's configured token, time or cost budget.",
            )
            record_audit_event(
                session,
                task=task,
                event_type="model_budget_exceeded",
                from_state=task.state,
                to_state=task.state,
                actor=actor,
                user_id=owner.user_id,
                details={
                    "provider": result.provider,
                    "used_tokens": result.used_tokens,
                    "used_seconds": result.used_seconds,
                    "used_cost_usd": result.used_cost_usd,
                },
            )
            session.commit()
            raise HTTPException(
                429,
                "Agent run exceeded the task's configured token, time or cost budget.",
            )
        verified_artifacts = validate_patch_artifacts(
            result.artifacts,
            allowed_paths=agent_input.allowed_paths,
            protected_paths=agent_input.protected_paths,
        )
        patch = parse_and_validate_patch(
            result.diff_text,
            allowed_paths=agent_input.allowed_paths,
            protected_paths=agent_input.protected_paths,
            artifacts=verified_artifacts,
        )
        if isinstance(agent, VercelSandboxCodingAgent):
            persist_coding_checkpoint(
                "patch_verified",
                {
                    "diff_text": result.diff_text,
                    "artifacts": verified_artifacts,
                    "patch_sha256": patch.patch_sha256,
                    "changed_files": patch.changed_files,
                    "added_lines": patch.added_lines,
                    "deleted_lines": patch.deleted_lines,
                    "usage": {
                        "total_tokens": result.used_tokens,
                        "cost_usd": result.used_cost_usd,
                        "used_seconds": result.used_seconds,
                        "provider": route_details.get("provider"),
                        "model": route_details.get("model"),
                        "served_model": route_details.get("served_model"),
                        "routed_via": route_details.get("served_provider"),
                        "cost_reported": route_details.get("cost_reported"),
                        "latency_ms": route_details.get("latency_ms"),
                        "attempts": route_details.get("attempts"),
                        "fallback_used": route_details.get("fallback_used"),
                        "prompt_tokens": route_details.get("prompt_tokens"),
                        "completion_tokens": route_details.get("completion_tokens"),
                        "prompt_tokens_reported": route_details.get("prompt_tokens_reported"),
                        "completion_tokens_reported": route_details.get(
                            "completion_tokens_reported"
                        ),
                        "total_tokens_reported": route_details.get("total_tokens_reported"),
                    },
                },
            )
    except SandboxUnavailableError as exc:
        if isinstance(agent, VercelSandboxCodingAgent):
            current_checkpoint = dict(task.coding_checkpoint or {})
            next_status = (
                "sandbox_failed" if current_checkpoint.get("diff_text") else "coding_failed"
            )
            persist_coding_checkpoint(next_status, {"last_error": str(exc)[:1000]})
        transition_task_state(
            session,
            task,
            "failed",
            event_type="execution_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail=str(exc),
        )
        session.commit()
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ScopeViolationError as exc:
        if isinstance(agent, VercelSandboxCodingAgent):
            persist_coding_checkpoint("scope_rejected", {"last_error": str(exc)[:1000]})
        transition_task_state(
            session,
            task,
            "failed",
            event_type="scope_violation",
            actor=actor,
            user_id=owner.user_id,
            error_detail=str(exc),
        )
        session.commit()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (
        httpx.HTTPError,
        ModelRouteExhausted,
        ProviderConnectionError,
        ProviderHTTPError,
        ProviderInvalidResponseError,
        ProviderRefusalError,
        TypeError,
        ValueError,
        TimeoutError,
    ) as exc:
        failure = f"Coding agent run failed: {describe_model_failure(exc)}."
        logger.warning("Task %s: %s", task.id, failure)
        if owner.user_id is not None:
            provider_failures = list(getattr(exc, "failures", []) or [])
            if not provider_failures:
                provider_failures = [
                    (
                        agent_profile.provider if agent_profile else "configured-provider",
                        agent_profile.model if agent_profile else None,
                        exc,
                    )
                ]
            total_latency_ms = max(
                0,
                int(
                    getattr(exc, "latency_ms", 0)
                    or getattr(coding_provider, "total_latency_ms", 0)
                    or 0
                ),
            )
            for failure_index, (failed_provider, failed_model, provider_error) in enumerate(
                provider_failures
            ):
                is_timeout = isinstance(provider_error, (TimeoutError, httpx.TimeoutException)) or (
                    isinstance(provider_error, ProviderConnectionError) and provider_error.timed_out
                )
                error_code = (
                    "provider_timeout"
                    if is_timeout
                    else "provider_http_error"
                    if isinstance(provider_error, ProviderHTTPError)
                    else "provider_invalid_response"
                    if isinstance(provider_error, ProviderInvalidResponseError)
                    else "provider_unavailable"
                )
                record_model_usage(
                    session,
                    user_id=owner.user_id,
                    agent_role=agent_profile.role if agent_profile else "coding",
                    provider=str(failed_provider or "configured-provider"),
                    requested_model=agent_profile.model if agent_profile else None,
                    served_model=str(failed_model) if failed_model else None,
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    cost_usd=None,
                    cost_reported=False,
                    latency_ms=total_latency_ms
                    if failure_index == len(provider_failures) - 1
                    else 0,
                    status="failed",
                    fallback_used=failure_index > 0,
                    attempt_count=1,
                    error_code=error_code,
                    task_id=task.id,
                    profile_id=agent_profile.id if agent_profile else None,
                )
            if total_latency_ms:
                budget.used_seconds = min(
                    budget.max_wall_seconds,
                    budget.used_seconds + (total_latency_ms + 999) // 1000,
                )
                task.budget = budget.model_dump(mode="json")
        if isinstance(agent, VercelSandboxCodingAgent):
            current_checkpoint = dict(task.coding_checkpoint or {})
            # Preserve a completed diff so a timeout during sandbox provisioning/checks
            # recovers from the patch rather than paying for another model generation.
            next_status = (
                "sandbox_failed" if current_checkpoint.get("diff_text") else "coding_failed"
            )
            persist_coding_checkpoint(next_status, {"last_error": failure[:1000]})
        transition_task_state(
            session,
            task,
            "failed",
            event_type="execution_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail=failure,
        )
        session.commit()
        raise HTTPException(
            # A rejected key or a refusal will not fix itself, so do not retry it.
            status_code=(
                422
                if isinstance(exc, ProviderRefusalError)
                or (isinstance(exc, ProviderHTTPError) and not exc.retryable)
                else 502
            ),
            detail=failure,
        ) from exc

    task.budget = budget.model_dump(mode="json")
    task.patch_metadata = patch.model_dump(mode="json")
    task.run_id = result.run_id
    # Artifact bytes are stored separately from the human-readable patch manifest.
    # Replacing an attempt is transactional with its task.patch_metadata update.
    session.execute(
        delete(ContributionPatchArtifact).where(ContributionPatchArtifact.task_id == task.id)
    )
    for artifact in verified_artifacts:
        session.add(
            ContributionPatchArtifact(
                task_id=task.id,
                user_id=owner.user_id,
                path=artifact["path"],
                media_type=artifact["media_type"],
                content_base64=artifact["content_base64"],
                sha256=artifact["sha256"],
                size_bytes=artifact["size_bytes"],
            )
        )
    if isinstance(agent, VercelSandboxCodingAgent):
        persist_coding_checkpoint(
            "completed",
            {
                "diff_text": result.diff_text,
                "patch_sha256": patch.patch_sha256,
                "changed_files": patch.changed_files,
                "added_lines": patch.added_lines,
                "deleted_lines": patch.deleted_lines,
            },
        )
    for ev in result.events[:20]:
        record_audit_event(
            session,
            task=task,
            event_type=f"agent:{ev.kind}",
            from_state=task.state,
            to_state=task.state,
            actor=f"agent:{agent.name}",
            user_id=owner.user_id,
            details={
                "message": ev.message[:500],
                "timestamp": ev.timestamp,
                "metadata": ev.metadata,
            },
        )

    transition_task_state(
        session,
        task,
        "validating",
        event_type="patch_collected",
        actor=f"agent:{agent.name}",
        user_id=owner.user_id,
        details={
            "patch_sha256": patch.patch_sha256,
            "changed_files": patch.changed_files,
            "added_lines": patch.added_lines,
            "deleted_lines": patch.deleted_lines,
        },
    )
    session.commit()
    session.refresh(task)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/validate",
    response_model=TaskDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
async def validate_task(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    if task.state != "validating":
        raise HTTPException(
            status_code=409,
            detail=f"Task must be in 'validating' state to run validation (current: '{task.state}').",
        )

    settings = get_settings(request)
    http_client = getattr(request.app.state, "sandbox_http_client", None)
    actor = actor_label(owner.user_id)
    try:
        report = await validate_task_patch(
            session=session,
            task=task,
            owner_id=owner.user_id,
            sandbox_settings=settings.sandbox,
            http_client=http_client,
        )
    except SandboxQuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except DependencyInstallError as exc:
        # The patch was not tested, so keep it and leave the task ready to validate again.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SandboxUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        transition_task_state(
            session,
            task,
            "failed",
            event_type="validation_failed",
            actor=actor,
            user_id=owner.user_id,
            error_detail="Isolated validation runner failed.",
        )
        session.commit()
        raise HTTPException(status_code=502, detail="Isolated sandbox validation failed.") from exc

    task.validation_results = report.model_dump(mode="json")
    next_state = (
        "revision_requested"
        if (report.secret_findings or report.scope_findings)
        else "awaiting_review"
    )
    transition_task_state(
        session,
        task,
        next_state,
        event_type="validation_completed",
        actor=actor,
        user_id=owner.user_id,
        details={
            "overall_status": report.overall_status,
            "workspace_id": str(report.workspace_id) if report.workspace_id else None,
            "cleanup_verified": report.cleanup_verified,
            "blocking_count": len(report.blocking_issues),
        },
        error_detail="; ".join(report.blocking_issues)
        if next_state == "revision_requested"
        else None,
    )
    session.commit()
    session.refresh(task)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/retry",
    response_model=TaskDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def retry_task(task_id: uuid.UUID, session: DbSession, owner: Owner) -> TaskDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)

    budget = ExecutionBudget.model_validate(task.budget)
    if task.execution_plan is not None and task.retry_count >= budget.max_retries:
        raise HTTPException(
            status_code=409,
            detail=f"Task has reached maximum coding attempts ({budget.max_retries}). Review the failure or revise the task before retrying.",
        )

    actor = actor_label(owner.user_id)
    next_state = "awaiting_execution" if task.execution_plan is not None else "created"
    try:
        transition_task_state(
            session,
            task,
            next_state,
            event_type="task_retried",
            actor=actor,
            user_id=owner.user_id,
            details={
                "coding_attempts_used": task.retry_count,
                "next_coding_attempt_is_charged_only_when_execution_starts": True,
            },
        )
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # A manual retry explicitly discards the failed patch/checkpoint. Automatic
    # worker recovery uses the persisted checkpoint instead; these paths must not mix.
    task.patch_metadata = None
    task.validation_results = None
    task.run_id = None
    task.coding_checkpoint = None
    session.execute(
        delete(ContributionPatchArtifact).where(ContributionPatchArtifact.task_id == task.id)
    )
    # A manual state transition does not itself execute a model. Keep the coding
    # attempt count unchanged; execute_task charges it after source retrieval succeeds.
    task.error_detail = None
    session.commit()
    session.refresh(task)
    return _to_detail(session, task)


@router.post(
    "/{task_id}/cancel",
    response_model=TaskDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
async def cancel_task(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> TaskDetailResponse:
    existing = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    if existing.run_id and existing.state == "executing":
        settings = get_settings(request)
        http_client = getattr(request.app.state, "sandbox_http_client", None)
        try:
            agent = select_coding_agent(
                settings.sandbox,
                requested_agent=existing.agent_provider,
                http_client=http_client,
            )
            await agent.cancel(existing.run_id)
        except (SandboxUnavailableError, httpx.HTTPError, ValueError):
            pass
    try:
        task = task_store.cancel_task(session, task_id, owner_id=owner.user_id)
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    workflow = workflow_orchestrator.get_workflow(session, task_id=task_id, owner_id=owner.user_id)
    if workflow is not None and workflow.status not in {"completed", "failed", "cancelled"}:
        try:
            workflow_orchestrator.cancel_workflow(session, workflow)
        except workflow_orchestrator.WorkflowConflictError:
            pass
    return _to_detail(session, task)


@router.post(
    "/{task_id}/workflow",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=WorkflowDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def start_contribution_workflow(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
    response: Response,
) -> WorkflowDetailResponse:
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if task is None:
        raise HTTPException(status_code=404, detail=NOT_FOUND_DETAIL)
    _require_agent_workflows(request)
    if owner.user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Sign in with GitHub before starting a contribution workflow.",
        )
    # Custom profiles may opt into autonomous PR submission. The built-in
    # FreeLLMAPI-backed agent defaults to review-before-submit when no ready
    # Coding profile exists; model connectivity never grants submission autonomy.
    autonomy_policy = "review_before_submit"
    selection = select_agent_for_stage(
        session,
        user_id=owner.user_id,
        stage="Develop",
        executor="coding_patch",
        required_tools={"sandbox.write"},
    )
    profile = selection[1] if selection is not None else None
    if profile is not None:
        autonomy_policy = profile.autonomy_policy
    try:
        workflow, created = workflow_orchestrator.start_workflow(
            session,
            task=task,
            owner_id=owner.user_id,
            autonomy_policy=autonomy_policy,
        )
    except workflow_orchestrator.WorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not created:
        response.status_code = status.HTTP_200_OK
    return _to_workflow_detail(session, workflow)


@router.get(
    "/{task_id}/workflow",
    response_model=WorkflowDetailResponse,
    responses={404: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def get_contribution_workflow(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
) -> WorkflowDetailResponse:
    workflow = workflow_orchestrator.get_workflow(session, task_id=task_id, owner_id=owner.user_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Contribution workflow not found.")
    return _to_workflow_detail(session, workflow)


@router.post(
    "/{task_id}/workflow/pause",
    response_model=WorkflowDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def pause_contribution_workflow(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
) -> WorkflowDetailResponse:
    workflow = workflow_orchestrator.get_workflow(session, task_id=task_id, owner_id=owner.user_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Contribution workflow not found.")
    try:
        workflow_orchestrator.pause_workflow(session, workflow)
    except workflow_orchestrator.WorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _to_workflow_detail(session, workflow)


@router.post(
    "/{task_id}/workflow/resume",
    response_model=WorkflowDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def resume_contribution_workflow(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> WorkflowDetailResponse:
    workflow = workflow_orchestrator.get_workflow(session, task_id=task_id, owner_id=owner.user_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Contribution workflow not found.")
    _require_agent_workflows(request)
    task = task_store.get_task(session, task_id, owner_id=owner.user_id)
    if (
        workflow.current_stage == "Submit PR"
        and workflow.autonomy_policy == "review_before_submit"
        and (task is None or task.state != "approved")
    ):
        raise HTTPException(
            status_code=409,
            detail="Approve the validated patch before resuming the workflow to submit its PR.",
        )
    try:
        workflow_orchestrator.resume_workflow(session, workflow)
    except workflow_orchestrator.WorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _to_workflow_detail(session, workflow)


@router.post(
    "/{task_id}/workflow/retry-stage",
    response_model=WorkflowDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def retry_failed_workflow_stage(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> WorkflowDetailResponse:
    workflow = workflow_orchestrator.get_workflow(session, task_id=task_id, owner_id=owner.user_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Contribution workflow not found.")
    _require_agent_workflows(request)
    try:
        workflow_orchestrator.retry_failed_stage(session, workflow)
    except workflow_orchestrator.WorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _to_workflow_detail(session, workflow)


@router.post(
    "/{task_id}/workflow/retry",
    response_model=WorkflowDetailResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, **COMMON_RESPONSES},
)
def retry_contribution_workflow(
    task_id: uuid.UUID,
    session: DbSession,
    owner: Owner,
    request: Request,
) -> WorkflowDetailResponse:
    workflow = workflow_orchestrator.get_workflow(session, task_id=task_id, owner_id=owner.user_id)
    if workflow is None:
        raise HTTPException(status_code=404, detail="Contribution workflow not found.")
    _require_agent_workflows(request)
    try:
        workflow_orchestrator.retry_workflow(session, workflow)
    except workflow_orchestrator.WorkflowConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _to_workflow_detail(session, workflow)
