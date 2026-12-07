"""Privacy-safe model usage event persistence and owner-scoped summaries."""

from uuid import UUID

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models import ModelUsageEvent


def record_model_usage(
    session: Session,
    *,
    user_id: UUID,
    agent_role: str,
    provider: str,
    served_provider: str | None = None,
    requested_model: str | None,
    served_model: str | None,
    prompt_tokens: int | None,
    completion_tokens: int | None,
    total_tokens: int | None,
    cost_usd: float | None,
    cost_reported: bool = False,
    latency_ms: int,
    status: str,
    fallback_used: bool = False,
    attempt_count: int = 1,
    error_code: str | None = None,
    task_id: UUID | None = None,
    workflow_id: UUID | None = None,
    profile_id: UUID | None = None,
) -> ModelUsageEvent:
    """Persist accounting metadata only. Never pass prompts, outputs, keys or raw payloads."""
    safe_cost = cost_usd if cost_reported and cost_usd is not None else None
    event = ModelUsageEvent(
        user_id=user_id,
        task_id=task_id,
        workflow_id=workflow_id,
        profile_id=profile_id,
        agent_role=agent_role[:40],
        provider=provider[:64],
        served_provider=served_provider[:64] if served_provider else None,
        requested_model=requested_model[:200] if requested_model else None,
        served_model=served_model[:200] if served_model else None,
        prompt_tokens=max(0, prompt_tokens) if prompt_tokens is not None else None,
        completion_tokens=max(0, completion_tokens) if completion_tokens is not None else None,
        total_tokens=max(0, total_tokens) if total_tokens is not None else None,
        cost_usd=safe_cost,
        cost_source="provider_reported" if safe_cost is not None else "unknown",
        latency_ms=max(0, latency_ms),
        status=status,
        fallback_used=fallback_used,
        attempt_count=max(1, attempt_count),
        error_code=error_code[:64] if error_code else None,
    )
    session.add(event)
    return event


def list_model_usage(session: Session, *, user_id: UUID, limit: int = 100) -> list[ModelUsageEvent]:
    """Return only the authenticated user's newest usage events."""
    return list(
        session.scalars(
            select(ModelUsageEvent)
            .where(ModelUsageEvent.user_id == user_id)
            .order_by(ModelUsageEvent.created_at.desc())
            .limit(max(1, min(limit, 200)))
        )
    )


def summarize_model_usage(session: Session, *, user_id: UUID) -> dict[str, int | float]:
    row = session.execute(
        select(
            func.count(ModelUsageEvent.id),
            func.coalesce(func.sum(ModelUsageEvent.total_tokens), 0),
            func.coalesce(func.sum(ModelUsageEvent.cost_usd), 0.0),
            func.sum(case((ModelUsageEvent.status == "completed", 1), else_=0)),
            func.sum(case((ModelUsageEvent.status == "failed", 1), else_=0)),
        ).where(ModelUsageEvent.user_id == user_id)
    ).one()
    return {
        "requests": int(row[0] or 0),
        "total_tokens": int(row[1] or 0),
        "reported_cost_usd": float(row[2] or 0.0),
        "completed": int(row[3] or 0),
        "failed": int(row[4] or 0),
    }
