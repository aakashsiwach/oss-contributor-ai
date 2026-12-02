import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

OPPORTUNITY_TYPES = ("repository", "issue")

TASK_STATES = (
    "created",
    "qualifying",
    "context_building",
    "analyzing",
    "planning",
    "awaiting_execution",
    "executing",
    "validating",
    "awaiting_review",
    "approved",
    "rejected",
    "revision_requested",
    "completed",
    "failed",
    "cancelled",
    "expired",
)
_TASK_STATES_SQL = ", ".join(f"'{state}'" for state in TASK_STATES)

_OWNED = "user_id IS NOT NULL"
_UNOWNED = "user_id IS NULL"


def utcnow() -> datetime:
    return datetime.now(UTC)


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, server_default=func.now())


def _updated_at() -> Mapped[datetime]:
    return mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, server_default=func.now()
    )


class User(Base):
    """A person who signed in with GitHub. Keyed by GitHub's stable numeric user id."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    github_user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    github_login: Mapped[str] = mapped_column(String(100))
    avatar_url: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class GitHubCredential(Base):
    """A user's GitHub tokens, encrypted with TOKEN_ENCRYPTION_KEY. Never returned by the API."""

    __tablename__ = "github_credentials"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    access_token_encrypted: Mapped[str] = mapped_column(Text)
    access_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refresh_token_encrypted: Mapped[str | None] = mapped_column(Text)
    refresh_token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scopes: Mapped[str] = mapped_column(String(500), default="", server_default="")
    updated_at: Mapped[datetime] = _updated_at()


class UserSession(Base):
    """Server-side session. Only the SHA-256 of the cookie value is stored."""

    __tablename__ = "user_sessions"
    __table_args__ = (Index(None, "user_id"), Index(None, "expires_at"))

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )


class SavedOpportunity(Base):
    """A GitHub repository or issue saved from discovery.

    ``github_id`` is GitHub's numeric id, unique per object type. Each owner can save a
    GitHub object once. ``user_id`` is NULL for records saved while sign-in was not
    required; those form one shared list with the same one-save-per-object rule.
    """

    __tablename__ = "saved_opportunities"
    __table_args__ = (
        CheckConstraint(
            "opportunity_type IN ('repository', 'issue')",
            name="opportunity_type",
        ),
        CheckConstraint(
            "(opportunity_type = 'issue' AND issue_number IS NOT NULL)"
            " OR (opportunity_type = 'repository' AND issue_number IS NULL)",
            name="issue_number_matches_type",
        ),
        Index(None, "created_at"),
        Index(None, "repository_full_name"),
        Index(
            "uq_saved_opportunities_owner_object",
            "user_id",
            "opportunity_type",
            "github_id",
            unique=True,
            postgresql_where=text(_OWNED),
            sqlite_where=text(_OWNED),
        ),
        Index(
            "uq_saved_opportunities_shared_object",
            "opportunity_type",
            "github_id",
            unique=True,
            postgresql_where=text(_UNOWNED),
            sqlite_where=text(_UNOWNED),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE")
    )
    opportunity_type: Mapped[str] = mapped_column(String(20))
    github_id: Mapped[int] = mapped_column(BigInteger)
    github_url: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500))
    repository_full_name: Mapped[str] = mapped_column(String(150))
    issue_number: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(100))
    labels: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    state: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class RepoContext(Base):
    """Persisted Stage 2 zero-execution repository inspection and Stage 3 OSV findings."""

    __tablename__ = "repo_contexts"
    __table_args__ = (
        Index(None, "created_at"),
        Index(None, "repository_full_name"),
        Index(None, "opportunity_id"),
        Index(None, "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("saved_opportunities.id", ondelete="SET NULL"),
        nullable=True,
    )
    repository_full_name: Mapped[str] = mapped_column(String(150))
    github_url: Mapped[str] = mapped_column(String(500))
    ref_requested: Mapped[str | None] = mapped_column(String(120))
    commit_sha: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="ready", server_default="ready")
    trust_warning: Mapped[str] = mapped_column(Text)
    osv_status: Mapped[str] = mapped_column(String(32))
    detected_stack: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    repo_map: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    project_docs: Mapped[list[dict]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    dependencies: Mapped[list[dict]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    vulnerabilities: Mapped[list[dict]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class ContributionTask(Base):
    """Persisted Stage 4+ bounded contribution task and execution lifecycle state."""

    __tablename__ = "contribution_tasks"
    __table_args__ = (
        CheckConstraint(f"state IN ({_TASK_STATES_SQL})", name="task_state"),
        Index(None, "created_at"),
        Index(None, "user_id"),
        Index(None, "state"),
        Index(None, "repository_full_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("saved_opportunities.id", ondelete="SET NULL"), nullable=True
    )
    context_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("repo_contexts.id", ondelete="SET NULL"), nullable=True
    )
    repository_full_name: Mapped[str] = mapped_column(String(150))
    issue_number: Mapped[int | None] = mapped_column(Integer)
    github_url: Mapped[str] = mapped_column(String(500))
    pinned_commit_sha: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(500))
    task_description: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(32), default="created", server_default="created")
    execution_plan: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    scope_controls: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    agent_provider: Mapped[str | None] = mapped_column(String(64))
    agent_model: Mapped[str | None] = mapped_column(String(120))
    run_id: Mapped[str | None] = mapped_column(String(120))
    budget: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    patch_metadata: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    validation_results: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class TaskAuditEvent(Base):
    """Append-only audit trail for task planning, execution, validation, and approval."""

    __tablename__ = "task_audit_events"
    __table_args__ = (
        Index(None, "task_id"),
        Index(None, "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(64))
    from_state: Mapped[str | None] = mapped_column(String(32))
    to_state: Mapped[str | None] = mapped_column(String(32))
    actor: Mapped[str] = mapped_column(String(120))
    details: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    created_at: Mapped[datetime] = _created_at()


class SandboxWorkspace(Base):
    """Persisted Stage 5 disposable sandbox workspace lifecycle & resource record."""

    __tablename__ = "sandbox_workspaces"
    __table_args__ = (
        Index(None, "task_id"),
        Index(None, "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    repository_full_name: Mapped[str] = mapped_column(String(150))
    pinned_commit_sha: Mapped[str] = mapped_column(String(64))
    runtime_profile: Mapped[str] = mapped_column(String(64), default="runsc")
    status: Mapped[str] = mapped_column(String(32), default="created")
    cleanup_status: Mapped[str] = mapped_column(String(32), default="pending")
    limits: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    resource_usage: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    exit_code: Mapped[int | None] = mapped_column(Integer)
    logs_excerpt: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    destroyed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
