"""Per-user agent profiles and privacy-safe test-run history."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from app.agent_registry import agent_definitions_for_stage
from app.ai_provider_store import UserAIProvider
from app.db import Base
from app.models import ModelUsageEvent


class UserAgentProfile(Base):
    """User-owned configuration for one fixed, policy-bounded agent role."""

    __tablename__ = "user_agent_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", "role", name="uq_user_agent_profile_role"),
        CheckConstraint(
            "autonomy_policy IN ('review_before_submit', 'autonomous_pr_submission')",
            name="agent_autonomy_policy",
        ),
        Index(None, "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    instructions: Mapped[str] = mapped_column(Text, default="", server_default="")
    allowed_tools: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list, nullable=False
    )
    context_budget: Mapped[int] = mapped_column(Integer, default=16000, server_default="16000")
    max_output_tokens: Mapped[int] = mapped_column(Integer, default=2048, server_default="2048")
    max_wall_seconds: Mapped[int] = mapped_column(Integer, default=60, server_default="60")
    max_cost_usd: Mapped[float] = mapped_column(Float, default=1.0, server_default="1.0")
    fallback_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    autonomy_policy: Mapped[str] = mapped_column(
        String(40), default="review_before_submit", server_default="review_before_submit"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
        server_default=func.now(),
    )


class UserAgentRun(Base):
    """Metadata-only history for agent profile test runs; never stores prompts or outputs."""

    __tablename__ = "user_agent_runs"
    __table_args__ = (
        Index(None, "user_id", "created_at"),
        Index(None, "profile_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user_agent_profiles.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def get_ready_agent_profile(
    session: Session,
    *,
    user_id: uuid.UUID,
    role: str,
    require_github_write_scope: bool = True,
) -> UserAgentProfile | None:
    """Return a profile with a current provider validation and successful test run.

    GitHub write permission is optional for planning and isolated coding. Callers
    that create unattended contribution jobs can keep the default write-scope gate.
    """
    if require_github_write_scope:
        from app.github_permissions import has_public_repository_write_scope

        if not has_public_repository_write_scope(session, user_id):
            return None
    profile = session.scalar(
        select(UserAgentProfile).where(
            UserAgentProfile.user_id == user_id,
            UserAgentProfile.role == role,
            UserAgentProfile.enabled.is_(True),
        )
    )
    if profile is None or not profile.provider or not profile.model:
        return None

    provider = session.scalar(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user_id,
            UserAIProvider.provider == profile.provider,
            UserAIProvider.enabled.is_(True),
            UserAIProvider.last_validation_status == "valid",
        )
    )
    if provider is None or provider.last_validated_at is None:
        return None

    latest_run = session.scalars(
        select(UserAgentRun)
        .where(
            UserAgentRun.user_id == user_id,
            UserAgentRun.profile_id == profile.id,
            UserAgentRun.role == role,
        )
        .order_by(UserAgentRun.created_at.desc())
        .limit(1)
    ).first()
    if latest_run is None or latest_run.status != "completed":
        return None

    def as_utc(value: datetime) -> datetime:
        return value if value.tzinfo else value.replace(tzinfo=UTC)

    if as_utc(latest_run.created_at) < as_utc(profile.updated_at):
        return None
    if as_utc(latest_run.created_at) < as_utc(provider.last_validated_at):
        return None
    return profile


def select_agent_for_stage(
    session: Session,
    *,
    user_id: uuid.UUID,
    stage: str,
    executor: str,
    required_tools: set[str] | None = None,
    require_github_write_scope: bool = True,
) -> tuple[dict[str, object], UserAgentProfile | None] | None:
    """Select one registry agent for an existing executor, with an optional custom profile.

    Registry-defined built-in agents remain eligible without per-agent setup.
    An explicitly saved but disabled or unready custom profile is not selected.
    """
    if require_github_write_scope:
        from app.github_permissions import has_public_repository_write_scope

        if not has_public_repository_write_scope(session, user_id):
            return None

    free_gateway_ready = (
        session.scalar(
            select(UserAIProvider.id).where(
                UserAIProvider.user_id == user_id,
                UserAIProvider.provider == "freellmapi",
                UserAIProvider.enabled.is_(True),
                UserAIProvider.last_validation_status == "valid",
                UserAIProvider.encrypted_api_key.is_not(None),
                UserAIProvider.base_url.is_not(None),
            )
        )
        is not None
    )
    free_openrouter_ready = (
        session.scalar(
            select(UserAIProvider.id).where(
                UserAIProvider.user_id == user_id,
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
        is not None
    )
    required = required_tools or set()
    ranked: list[tuple[int, int, float, int, dict[str, object], UserAgentProfile | None]] = []
    for index, definition in enumerate(agent_definitions_for_stage(stage, executor)):
        role = str(definition["role"])
        supported = set(definition.get("supported_tools") or [])
        if not required.issubset(supported):
            continue

        profile_row = session.scalar(
            select(UserAgentProfile).where(
                UserAgentProfile.user_id == user_id,
                UserAgentProfile.role == role,
            )
        )
        profile: UserAgentProfile | None = None
        if profile_row is not None:
            if not profile_row.enabled:
                continue
            profile = get_ready_agent_profile(
                session,
                user_id=user_id,
                role=role,
                require_github_write_scope=require_github_write_scope,
            )
            if profile is None or not required.issubset(set(profile.allowed_tools or [])):
                continue
        elif not (free_gateway_ready or free_openrouter_ready):
            continue

        recent_runs = session.scalars(
            select(UserAgentRun)
            .where(UserAgentRun.user_id == user_id, UserAgentRun.role == role)
            .order_by(UserAgentRun.created_at.desc())
            .limit(20)
        ).all()
        usage_events = session.scalars(
            select(ModelUsageEvent)
            .where(
                ModelUsageEvent.user_id == user_id,
                ModelUsageEvent.agent_role == role,
            )
            .order_by(ModelUsageEvent.created_at.desc())
            .limit(100)
        ).all()

        usage_success_rate = (
            (sum(event.status == "completed" for event in usage_events) + 1)
            / (len(usage_events) + 2)
            if usage_events
            else 0.5
        )
        run_success_rate = (
            (sum(run.status == "completed" for run in recent_runs) + 1) / (len(recent_runs) + 2)
            if recent_runs
            else 0.5
        )
        success_rate = 0.7 * usage_success_rate + 0.3 * run_success_rate
        latency_samples = [event.latency_ms for event in usage_events] or [
            run.latency_ms for run in recent_runs
        ]
        average_latency = (
            sum(max(0, latency) for latency in latency_samples) / len(latency_samples)
            if latency_samples
            else 0.0
        )
        score = success_rate * 100 - min(average_latency / 1000, 120) * 0.05
        profile_priority = 1 if profile is not None else 0
        exploration_priority = 1 if not recent_runs and not usage_events else 0
        ranked.append((profile_priority, exploration_priority, score, -index, definition, profile))

    if not ranked:
        return None
    _profile_priority, _exploration, _score, _stable_order, definition, profile = max(
        ranked, key=lambda item: (item[0], item[1], item[2], item[3])
    )
    return definition, profile


def get_ready_agent_profile_for_stage(
    session: Session,
    *,
    user_id: uuid.UUID,
    stage: str,
    executor: str,
    required_tools: set[str] | None = None,
) -> UserAgentProfile | None:
    """Choose one ready, tool-compatible agent using its observed run history.

    This is single-agent routing. A new specialist can join an existing executor
    by adding a registry definition and a configured, successfully tested profile.
    """
    required = required_tools or set()
    ranked: list[tuple[float, int, UserAgentProfile]] = []
    for index, definition in enumerate(agent_definitions_for_stage(stage, executor)):
        role = str(definition["role"])
        profile = get_ready_agent_profile(session, user_id=user_id, role=role)
        if profile is None or not required.issubset(set(profile.allowed_tools or [])):
            continue
        recent_runs = session.scalars(
            select(UserAgentRun)
            .where(UserAgentRun.user_id == user_id, UserAgentRun.role == role)
            .order_by(UserAgentRun.created_at.desc())
            .limit(20)
        ).all()
        if not recent_runs:
            continue
        completed_runs = sum(run.status == "completed" for run in recent_runs)
        run_success_rate = (completed_runs + 1) / (len(recent_runs) + 2)
        usage_events = session.scalars(
            select(ModelUsageEvent)
            .where(
                ModelUsageEvent.user_id == user_id,
                ModelUsageEvent.agent_role == role,
            )
            .order_by(ModelUsageEvent.created_at.desc())
            .limit(100)
        ).all()
        if usage_events:
            completed_usage = sum(event.status == "completed" for event in usage_events)
            usage_success_rate = (completed_usage + 1) / (len(usage_events) + 2)
            success_rate = 0.7 * usage_success_rate + 0.3 * run_success_rate
            average_latency = sum(max(0, event.latency_ms) for event in usage_events) / len(
                usage_events
            )
        else:
            success_rate = run_success_rate
            average_latency = sum(max(0, run.latency_ms) for run in recent_runs) / len(recent_runs)
        score = success_rate * 100 - min(average_latency / 1000, 120) * 0.05
        ranked.append((score, -index, profile))
    return max(ranked, key=lambda item: (item[0], item[1]))[2] if ranked else None
