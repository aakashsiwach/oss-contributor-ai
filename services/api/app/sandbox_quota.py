"""Free-tier Vercel Sandbox usage ledger and conservative Hobby circuit breakers."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import SandboxSettings
from app.models import SandboxUsageLedger, SandboxWorkspace
from app.sandbox_manager import reconcile_stale_workspaces
from app.schemas import SandboxQuotaResponse

SOFT_WARNING_RATIO = 0.75
ACCOUNTING_NOTE = (
    "Monthly usage ledger combines provider-reported and fallback estimates as a conservative "
    "local circuit breaker; Vercel Hobby dashboard billing usage remains authoritative."
)


class SandboxQuotaExceededError(Exception):
    """Raised when a sandbox request would exceed conservative free-tier thresholds."""


def current_period_month(now: datetime | None = None) -> str:
    dt = now or datetime.now(UTC)
    return dt.strftime("%Y-%m")


def get_sandbox_quota_status(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    settings: SandboxSettings,
    now: datetime | None = None,
) -> SandboxQuotaResponse:
    period = current_period_month(now)

    used_cpu_ms = int(
        session.scalar(
            select(func.coalesce(func.sum(SandboxUsageLedger.active_cpu_ms), 0)).where(
                SandboxUsageLedger.period_month == period
            )
        )
        or 0
    )
    total_runs = int(
        session.scalar(
            select(func.count())
            .select_from(SandboxUsageLedger)
            .where(SandboxUsageLedger.period_month == period)
        )
        or 0
    )
    user_runs_stmt = (
        select(func.count())
        .select_from(SandboxUsageLedger)
        .where(SandboxUsageLedger.period_month == period)
    )
    if owner_id is not None:
        user_runs_stmt = user_runs_stmt.where(SandboxUsageLedger.user_id == owner_id)
    user_runs = int(session.scalar(user_runs_stmt) or 0)

    reconcile_stale_workspaces(
        session, max_age_seconds=max(settings.max_session_timeout_seconds + 300, 2400)
    )
    active_sandboxes = int(
        session.scalar(
            select(func.count())
            .select_from(SandboxWorkspace)
            .where(SandboxWorkspace.status == "running")
        )
        or 0
    )

    remaining_cpu_ms = max(0, settings.monthly_cpu_limit_ms - used_cpu_ms)
    soft_warning = used_cpu_ms >= int(
        settings.monthly_cpu_limit_ms * SOFT_WARNING_RATIO
    ) or total_runs >= int(settings.monthly_run_limit * SOFT_WARNING_RATIO)

    reason: str | None = None
    if used_cpu_ms >= settings.monthly_cpu_limit_ms:
        reason = (
            f"Monthly free-tier Active CPU circuit breaker reached "
            f"({used_cpu_ms}/{settings.monthly_cpu_limit_ms} ms for {period})."
        )
    elif total_runs >= settings.monthly_run_limit:
        reason = (
            f"Monthly sandbox execution cap reached "
            f"({total_runs}/{settings.monthly_run_limit} runs for {period})."
        )
    elif owner_id is not None and user_runs >= settings.per_user_monthly_run_limit:
        reason = (
            f"Per-user monthly sandbox cap reached "
            f"({user_runs}/{settings.per_user_monthly_run_limit} runs for {period})."
        )
    elif active_sandboxes >= settings.max_concurrent_sandboxes:
        reason = (
            f"Maximum concurrent active sandboxes reached "
            f"({active_sandboxes}/{settings.max_concurrent_sandboxes})."
        )

    return SandboxQuotaResponse(
        period_month=period,
        provider=settings.effective_provider,
        configured=settings.configured,
        free_tier_mode=settings.free_tier_mode,
        used_cpu_ms=used_cpu_ms,
        monthly_cpu_limit_ms=settings.monthly_cpu_limit_ms,
        remaining_cpu_ms=remaining_cpu_ms,
        total_runs_this_month=total_runs,
        monthly_run_limit=settings.monthly_run_limit,
        user_runs_this_month=user_runs,
        per_user_monthly_run_limit=settings.per_user_monthly_run_limit,
        active_sandboxes=active_sandboxes,
        max_concurrent_sandboxes=settings.max_concurrent_sandboxes,
        soft_warning=soft_warning or reason is not None,
        circuit_breaker_tripped=reason is not None,
        circuit_breaker_reason=reason,
        accounting_note=ACCOUNTING_NOTE,
    )


def enforce_sandbox_quota(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    settings: SandboxSettings,
) -> SandboxQuotaResponse:
    snapshot = get_sandbox_quota_status(session, owner_id=owner_id, settings=settings)
    if snapshot.circuit_breaker_tripped and snapshot.circuit_breaker_reason:
        raise SandboxQuotaExceededError(snapshot.circuit_breaker_reason)
    return snapshot


def record_sandbox_usage(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
    provider: str,
    active_cpu_ms: int,
    wall_duration_ms: int,
    memory_mb: int = 0,
    telemetry_source: str = "provider_reported",
    now: datetime | None = None,
) -> SandboxUsageLedger:
    entry = SandboxUsageLedger(
        user_id=owner_id,
        workspace_id=workspace_id,
        period_month=current_period_month(now),
        provider=provider,
        active_cpu_ms=max(0, int(active_cpu_ms)),
        wall_duration_ms=max(0, int(wall_duration_ms)),
        memory_mb=max(0, int(memory_mb)),
        telemetry_source=telemetry_source,
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry
