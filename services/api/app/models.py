import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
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
    text,
    true,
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
    access_status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default="pending"
    )
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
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


class MCPAccessToken(Base):
    """Revocable per-user MCP bearer or OAuth access token. Only token hashes are stored."""

    __tablename__ = "mcp_access_tokens"
    __table_args__ = (
        Index(None, "user_id"),
        Index(None, "expires_at"),
        Index("ix_mcp_access_tokens_refresh_token_hash", "refresh_token_hash", unique=True),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(80))
    scopes: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    oauth_client_id: Mapped[str | None] = mapped_column(String(128))
    resource: Mapped[str | None] = mapped_column(String(512))
    refresh_token_hash: Mapped[str | None] = mapped_column(String(64))
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MCPOAuthClient(Base):
    """Public OAuth client registered through RFC 7591 dynamic client registration."""

    __tablename__ = "mcp_oauth_clients"

    client_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    client_name: Mapped[str] = mapped_column(String(100))
    redirect_uris: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list
    )
    grant_types: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list
    )
    response_types: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list
    )
    created_at: Mapped[datetime] = _created_at()


class MCPAuthorizationCode(Base):
    """Single-use, short-lived OAuth authorization code; only its hash is persisted."""

    __tablename__ = "mcp_authorization_codes"
    __table_args__ = (
        Index(None, "client_id"),
        Index(None, "user_id"),
        Index(None, "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    client_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("mcp_oauth_clients.client_id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    redirect_uri: Mapped[str] = mapped_column(String(2048))
    code_challenge: Mapped[str] = mapped_column(String(128))
    scopes: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list
    )
    resource: Mapped[str] = mapped_column(String(512))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
        Index("ix_repo_contexts_user_created", "user_id", "created_at"),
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
    analysis_findings: Mapped[list[dict]] = mapped_column(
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
    # Durable Develop checkpoint: the run id, model diff, sandbox identity and phase
    # survive an API/worker restart. Credentials and provider request bodies are never stored.
    coding_checkpoint: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    budget: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    coding_attempts_started: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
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


class ContributionPatchArtifact(Base):
    """Verified binary image artifact bound to one contribution patch and approval digest."""

    __tablename__ = "contribution_patch_artifacts"
    __table_args__ = (
        UniqueConstraint("task_id", "path", name="uq_contribution_patch_artifact_path"),
        Index(None, "task_id"),
        Index(None, "user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    path: Mapped[str] = mapped_column(String(300))
    media_type: Mapped[str] = mapped_column(String(40))
    content_base64: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()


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


class UserAuditEvent(Base):
    """Append-only audit trail for user-initiated external writes not bound to a task.

    ``details`` holds metadata only (target repository, resulting ids/URLs); never
    request bodies, tokens, or other secrets.
    """

    __tablename__ = "user_audit_events"
    __table_args__ = (
        Index(None, "user_id"),
        Index(None, "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(16))
    target: Mapped[str] = mapped_column(String(300))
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


class TaskApproval(Base):
    """Immutable Stage 6 human approval/rejection/revision decision bound to a patch SHA-256."""

    __tablename__ = "task_approvals"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('approved', 'rejected', 'revision_requested')",
            name="approval_decision",
        ),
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
    decision: Mapped[str] = mapped_column(String(32))
    patch_sha256: Mapped[str | None] = mapped_column(String(64))
    validation_waived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    waiver_reason: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str] = mapped_column(Text, default="", server_default="")
    actor: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = _created_at()


class ContributionPullRequest(Base):
    """Stage 7 draft PR created exclusively after an explicit patch-hash-bound approval."""

    __tablename__ = "pull_requests"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_pull_requests_task_id"),
        Index(None, "user_id"),
        Index(None, "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    approval_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("task_approvals.id", ondelete="RESTRICT")
    )
    repository_full_name: Mapped[str] = mapped_column(String(150))
    fork_full_name: Mapped[str] = mapped_column(String(150))
    branch_name: Mapped[str] = mapped_column(String(150))
    pr_number: Mapped[int] = mapped_column(Integer)
    pr_url: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    patch_sha256: Mapped[str] = mapped_column(String(64))
    draft: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    pr_state: Mapped[str] = mapped_column(String(32), default="open", server_default="open")
    ci_status: Mapped[str] = mapped_column(String(32), default="pending", server_default="pending")
    maintainer_outcome: Mapped[str] = mapped_column(
        String(32), default="pending", server_default="pending"
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class UserPreference(Base):
    """Stage 8 user preferences, exclusions, budgets, quotas, and scheduling config."""

    __tablename__ = "user_preferences"
    __table_args__ = (Index(None, "user_id", unique=True),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    preferred_languages: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    preferred_topics: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    excluded_repositories: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    daily_task_limit: Mapped[int] = mapped_column(Integer, default=5, server_default="5")
    default_max_tokens: Mapped[int] = mapped_column(Integer, default=40000, server_default="40000")
    default_max_wall_seconds: Mapped[int] = mapped_column(
        Integer, default=600, server_default="600"
    )
    schedule_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    ci_monitor_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    ci_repair_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    ci_monitor_cron: Mapped[str] = mapped_column(
        String(64), default="30 17 * * *", server_default="30 17 * * *"
    )
    autonomous_workflow_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )
    schedule_cron: Mapped[str] = mapped_column(
        String(64), default="0 9 * * *", server_default="0 9 * * *"
    )
    retention_days: Mapped[int] = mapped_column(Integer, default=90, server_default="90")
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class BackgroundJob(Base):
    """Stage 8 PostgreSQL-backed durable job queue (ADR-0005)."""

    __tablename__ = "background_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead_letter')",
            name="job_status",
        ),
        UniqueConstraint("idempotency_key", name="uq_background_jobs_idempotency_key"),
        Index(None, "user_id"),
        Index(None, "status", "run_after"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    job_type: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str | None] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(32), default="queued", server_default="queued")
    payload: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        server_default=text("'{}'"),
    )
    result: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    error_detail: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3")
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    leased_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    worker_id: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SandboxUsageLedger(Base):
    """Tracks per-run and monthly sandbox consumption for free-tier Hobby guardrails."""

    __tablename__ = "sandbox_usage_ledger"
    __table_args__ = (
        Index(None, "period_month"),
        Index(None, "user_id", "period_month"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("sandbox_workspaces.id", ondelete="SET NULL"), nullable=True
    )
    period_month: Mapped[str] = mapped_column(String(7))
    provider: Mapped[str] = mapped_column(String(32), default="vercel", server_default="vercel")
    active_cpu_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    wall_duration_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    memory_mb: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    telemetry_source: Mapped[str] = mapped_column(
        String(32), default="estimated", server_default="estimated"
    )
    created_at: Mapped[datetime] = _created_at()


class ContributionWorkflow(Base):
    """Durable orchestration record for one end-to-end contribution task."""

    __tablename__ = "contribution_workflows"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_contribution_workflows_task_id"),
        CheckConstraint(
            "status IN ('queued', 'running', 'paused', 'completed', 'failed', 'cancelled')",
            name="workflow_status",
        ),
        CheckConstraint(
            "autonomy_policy IN ('review_before_submit', 'autonomous_pr_submission')",
            name="workflow_autonomy_policy",
        ),
        Index(None, "user_id", "status"),
        Index(None, "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), default="queued", server_default="queued")
    current_stage: Mapped[str] = mapped_column(
        String(32), default="Discover", server_default="Discover"
    )
    autonomy_policy: Mapped[str] = mapped_column(
        String(40), default="review_before_submit", server_default="review_before_submit"
    )
    policy_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    correlation_id: Mapped[str] = mapped_column(String(64), unique=True)
    pause_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_retries: Mapped[int] = mapped_column(Integer, default=2, server_default="2")
    last_error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class WorkflowStageRun(Base):
    """Versioned, retryable execution record and evidence for one lifecycle stage attempt."""

    __tablename__ = "workflow_stage_runs"
    __table_args__ = (
        CheckConstraint(
            "stage_name IN ('Discover', 'Understand', 'Qualify', 'Plan', 'Develop', 'Test', 'Submit PR', 'Track contribution')",
            name="workflow_stage_name",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'skipped', 'cancelled')",
            name="workflow_stage_status",
        ),
        UniqueConstraint("workflow_id", "stage_name", "attempt", name="uq_workflow_stage_attempt"),
        UniqueConstraint("idempotency_key", name="uq_workflow_stage_idempotency_key"),
        Index(None, "workflow_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_workflows.id", ondelete="CASCADE")
    )
    stage_name: Mapped[str] = mapped_column(String(32))
    stage_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    attempt: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(24), default="queued", server_default="queued")
    idempotency_key: Mapped[str] = mapped_column(String(160))
    input_data: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=dict, server_default=text("'{}'")
    )
    output_data: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    evidence: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=dict, server_default=text("'{}'")
    )
    error_detail: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class ContributionSubmissionAttempt(Base):
    """Durable claim and recovery checkpoint for a task's single GitHub submission."""

    __tablename__ = "contribution_submission_attempts"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_contribution_submission_attempt_task"),
        CheckConstraint(
            "status IN ('in_progress', 'completed', 'failed')",
            name="submission_attempt_status",
        ),
        Index(None, "status", "lease_until"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(24), default="in_progress", server_default="in_progress"
    )
    attempt_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    patch_sha256: Mapped[str] = mapped_column(String(64))
    branch_name: Mapped[str] = mapped_column(String(160))
    fork_full_name: Mapped[str | None] = mapped_column(String(200))
    pr_number: Mapped[int | None] = mapped_column(Integer)
    pr_url: Mapped[str | None] = mapped_column(String(500))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class GitHubBuildRun(Base):
    """Owner-scoped GitHub Actions run snapshot for durable Build Monitor history."""

    __tablename__ = "github_build_runs"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "repository_full_name", "workflow_run_id", name="uq_github_build_run_owner"
        ),
        Index(None, "user_id", "updated_at"),
        Index(None, "repository_full_name", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"))
    repository_full_name: Mapped[str] = mapped_column(String(200))
    workflow_run_id: Mapped[int] = mapped_column(BigInteger)
    workflow_name: Mapped[str] = mapped_column(String(250))
    branch_name: Mapped[str | None] = mapped_column(String(250))
    head_sha: Mapped[str | None] = mapped_column(String(64))
    event: Mapped[str | None] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(32))
    conclusion: Mapped[str | None] = mapped_column(String(32))
    html_url: Mapped[str] = mapped_column(String(500))
    run_number: Mapped[int | None] = mapped_column(Integer)
    run_attempt: Mapped[int | None] = mapped_column(Integer)
    upstream_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upstream_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Plain JSON on PostgreSQL too, matching the column created by migration 0018.
    snapshot: Mapped[dict] = mapped_column(JSON(), default=dict, server_default=text("'{}'"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class ModelUsageEvent(Base):
    """Content-free, per-user accounting record for one model invocation."""

    __tablename__ = "model_usage_events"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'failed', 'cancelled')",
            name="model_usage_status",
        ),
        CheckConstraint(
            "cost_source IN ('provider_reported', 'estimated', 'unknown')",
            name="model_usage_cost_source",
        ),
        Index(None, "user_id", "created_at"),
        Index(None, "provider", "created_at"),
        Index(None, "task_id", "created_at"),
        Index(None, "workflow_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("contribution_workflows.id", ondelete="SET NULL"), nullable=True
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("contribution_tasks.id", ondelete="SET NULL"), nullable=True
    )
    profile_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("user_agent_profiles.id", ondelete="SET NULL"), nullable=True
    )
    agent_role: Mapped[str] = mapped_column(String(40), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    served_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    served_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_source: Mapped[str] = mapped_column(
        String(24), default="unknown", server_default="unknown"
    )
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    attempt_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = _created_at()


class GitHubRepositoryAutomation(Base):
    """Owner-scoped automation policy for one GitHub repository.

    Automatic merge is deliberately opt-in and requires every configured gate to pass.
    """

    __tablename__ = "github_repository_automations"
    __table_args__ = (
        UniqueConstraint("user_id", "repository_full_name", name="uq_github_repo_automation_owner"),
        CheckConstraint(
            "ci_failure_enabled IN (0, 1) AND issue_automation_enabled IN (0, 1) "
            "AND auto_merge_enabled IN (0, 1) AND require_human_review IN (0, 1)",
            name="github_repo_automation_boolean_flags",
        ),
        Index(None, "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    repository_full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    default_branch: Mapped[str] = mapped_column(String(250), default="main", server_default="main")
    ci_failure_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    issue_automation_enabled: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    auto_merge_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    require_human_review: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )
    required_checks: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list, server_default=text("'[]'")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class GitHubWebhookDelivery(Base):
    """Minimal, idempotent receipt for a signed GitHub webhook delivery."""

    __tablename__ = "github_webhook_deliveries"
    __table_args__ = (
        CheckConstraint(
            "processing_status IN ('accepted', 'ignored', 'failed')",
            name="github_webhook_processing_status",
        ),
        Index(None, "repository_full_name", "received_at"),
        Index(None, "event_name", "received_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    delivery_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    event_name: Mapped[str] = mapped_column(String(80), nullable=False)
    action: Mapped[str | None] = mapped_column(String(80), nullable=True)
    repository_full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    installation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(16), default="accepted", server_default="accepted"
    )
    queued_jobs: Mapped[list] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), default=list, server_default=text("'[]'")
    )
    received_at: Mapped[datetime] = _created_at()
