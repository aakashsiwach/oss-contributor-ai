"""Stage 8/9 transparent quality, outcome, token, and cost metrics endpoint."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import OpportunityOwner, auth_common_responses, get_opportunity_owner, owned_by
from app.db import get_db_session
from app.models import ContributionPullRequest, ContributionTask
from app.schemas import ErrorResponse, MetricsSummaryResponse

router = APIRouter(prefix="/api/v1/metrics", tags=["metrics"])

DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[OpportunityOwner, Depends(get_opportunity_owner)]
COMMON_RESPONSES = auth_common_responses(ErrorResponse)


@router.get("", response_model=MetricsSummaryResponse, responses=COMMON_RESPONSES)
def get_metrics(session: DbSession, owner: Owner) -> MetricsSummaryResponse:
    tasks = list(
        session.scalars(select(ContributionTask).where(owned_by(ContributionTask, owner.user_id)))
    )
    prs = list(
        session.scalars(
            select(ContributionPullRequest).where(owned_by(ContributionPullRequest, owner.user_id))
        )
    )

    total_tokens = 0
    total_seconds = 0
    total_cost = 0.0
    validation_passed = 0
    for task in tasks:
        budget = task.budget or {}
        total_tokens += int(budget.get("used_tokens") or 0)
        total_seconds += int(budget.get("used_seconds") or 0)
        total_cost += float(budget.get("used_cost_usd") or 0.0)
        val = task.validation_results or {}
        if val.get("overall_status") == "passed":
            validation_passed += 1

    return MetricsSummaryResponse(
        total_tasks=len(tasks),
        completed_tasks=sum(1 for t in tasks if t.state == "completed"),
        failed_tasks=sum(1 for t in tasks if t.state == "failed"),
        validation_passed_tasks=validation_passed,
        total_pull_requests=len(prs),
        merged_pull_requests=sum(1 for pr in prs if pr.pr_state == "merged"),
        closed_pull_requests=sum(1 for pr in prs if pr.pr_state == "closed"),
        total_tokens_used=total_tokens,
        total_wall_seconds=total_seconds,
        total_cost_usd=round(total_cost, 4),
    )
