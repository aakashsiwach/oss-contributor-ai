"""create task_approvals, pull_requests, user_preferences, background_jobs and repo_contexts.analysis_findings

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _timestamp(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.func.now() if not nullable else None,
        nullable=nullable,
    )


def upgrade() -> None:
    op.add_column(
        "repo_contexts",
        sa.Column(
            "analysis_findings",
            _json_type(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
    )

    op.create_table(
        "task_approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("decision", sa.String(length=32), nullable=False),
        sa.Column("patch_sha256", sa.String(length=64), nullable=True),
        sa.Column("validation_waived", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("waiver_reason", sa.Text(), nullable=True),
        sa.Column("comment", sa.Text(), server_default="", nullable=False),
        sa.Column("actor", sa.String(length=120), nullable=False),
        _timestamp("created_at"),
        sa.CheckConstraint(
            "decision IN ('approved', 'rejected', 'revision_requested')",
            name=op.f("ck_task_approvals_approval_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["contribution_tasks.id"],
            name=op.f("fk_task_approvals_task_id_contribution_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_task_approvals_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_approvals")),
    )
    op.create_index(op.f("ix_task_approvals_task_id"), "task_approvals", ["task_id"])
    op.create_index(op.f("ix_task_approvals_created_at"), "task_approvals", ["created_at"])

    op.create_table(
        "pull_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("approval_id", sa.Uuid(), nullable=False),
        sa.Column("repository_full_name", sa.String(length=150), nullable=False),
        sa.Column("fork_full_name", sa.String(length=150), nullable=False),
        sa.Column("branch_name", sa.String(length=150), nullable=False),
        sa.Column("pr_number", sa.Integer(), nullable=False),
        sa.Column("pr_url", sa.String(length=500), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("patch_sha256", sa.String(length=64), nullable=False),
        sa.Column("draft", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("pr_state", sa.String(length=32), server_default="open", nullable=False),
        sa.Column("ci_status", sa.String(length=32), server_default="pending", nullable=False),
        sa.Column(
            "maintainer_outcome", sa.String(length=32), server_default="pending", nullable=False
        ),
        _timestamp("last_synced_at", nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["approval_id"],
            ["task_approvals.id"],
            name=op.f("fk_pull_requests_approval_id_task_approvals"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["contribution_tasks.id"],
            name=op.f("fk_pull_requests_task_id_contribution_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_pull_requests_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pull_requests")),
        sa.UniqueConstraint("task_id", name="uq_pull_requests_task_id"),
    )
    op.create_index(op.f("ix_pull_requests_user_id"), "pull_requests", ["user_id"])
    op.create_index(op.f("ix_pull_requests_created_at"), "pull_requests", ["created_at"])

    op.create_table(
        "user_preferences",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "preferred_languages",
            _json_type(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "preferred_topics",
            _json_type(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "excluded_repositories",
            _json_type(),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("daily_task_limit", sa.Integer(), server_default="5", nullable=False),
        sa.Column("default_max_tokens", sa.Integer(), server_default="40000", nullable=False),
        sa.Column("default_max_wall_seconds", sa.Integer(), server_default="600", nullable=False),
        sa.Column("schedule_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "schedule_cron", sa.String(length=64), server_default="0 9 * * *", nullable=False
        ),
        sa.Column("retention_days", sa.Integer(), server_default="90", nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_preferences_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_preferences")),
    )
    op.create_index(
        op.f("ix_user_preferences_user_id"), "user_preferences", ["user_id"], unique=True
    )

    op.create_table(
        "background_jobs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("job_type", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=True),
        sa.Column("status", sa.String(length=32), server_default="queued", nullable=False),
        sa.Column("payload", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("result", _json_type(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="3", nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        _timestamp("run_after"),
        _timestamp("leased_until", nullable=True),
        sa.Column("worker_id", sa.String(length=120), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        _timestamp("completed_at", nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'dead_letter')",
            name=op.f("ck_background_jobs_job_status"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_background_jobs_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_background_jobs")),
        sa.UniqueConstraint("idempotency_key", name="uq_background_jobs_idempotency_key"),
    )
    op.create_index(op.f("ix_background_jobs_user_id"), "background_jobs", ["user_id"])
    op.create_index(
        op.f("ix_background_jobs_status_run_after"),
        "background_jobs",
        ["status", "run_after"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_background_jobs_status_run_after"), table_name="background_jobs")
    op.drop_index(op.f("ix_background_jobs_user_id"), table_name="background_jobs")
    op.drop_table("background_jobs")

    op.drop_index(op.f("ix_user_preferences_user_id"), table_name="user_preferences")
    op.drop_table("user_preferences")

    op.drop_index(op.f("ix_pull_requests_created_at"), table_name="pull_requests")
    op.drop_index(op.f("ix_pull_requests_user_id"), table_name="pull_requests")
    op.drop_table("pull_requests")

    op.drop_index(op.f("ix_task_approvals_created_at"), table_name="task_approvals")
    op.drop_index(op.f("ix_task_approvals_task_id"), table_name="task_approvals")
    op.drop_table("task_approvals")

    op.drop_column("repo_contexts", "analysis_findings")
