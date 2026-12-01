"""create contribution_tasks and task_audit_events

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TASK_STATES_SQL = (
    "'created', 'qualifying', 'context_building', 'analyzing', 'planning', "
    "'awaiting_execution', 'executing', 'validating', 'awaiting_review', "
    "'approved', 'rejected', 'revision_requested', 'completed', 'failed', "
    "'cancelled', 'expired'"
)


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
    op.create_table(
        "contribution_tasks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("opportunity_id", sa.Uuid(), nullable=True),
        sa.Column("context_id", sa.Uuid(), nullable=True),
        sa.Column("repository_full_name", sa.String(length=150), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=True),
        sa.Column("github_url", sa.String(length=500), nullable=False),
        sa.Column("pinned_commit_sha", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("task_description", sa.Text(), nullable=False),
        sa.Column("state", sa.String(length=32), server_default="created", nullable=False),
        sa.Column("execution_plan", _json_type(), nullable=True),
        sa.Column("scope_controls", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("agent_provider", sa.String(length=64), nullable=True),
        sa.Column("agent_model", sa.String(length=120), nullable=True),
        sa.Column("run_id", sa.String(length=120), nullable=True),
        sa.Column("budget", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("patch_metadata", _json_type(), nullable=True),
        sa.Column("validation_results", _json_type(), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            f"state IN ({TASK_STATES_SQL})", name=op.f("ck_contribution_tasks_task_state")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_contribution_tasks_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["opportunity_id"],
            ["saved_opportunities.id"],
            name=op.f("fk_contribution_tasks_opportunity_id_saved_opportunities"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["context_id"],
            ["repo_contexts.id"],
            name=op.f("fk_contribution_tasks_context_id_repo_contexts"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contribution_tasks")),
    )
    op.create_index(op.f("ix_contribution_tasks_created_at"), "contribution_tasks", ["created_at"])
    op.create_index(op.f("ix_contribution_tasks_user_id"), "contribution_tasks", ["user_id"])
    op.create_index(op.f("ix_contribution_tasks_state"), "contribution_tasks", ["state"])
    op.create_index(
        op.f("ix_contribution_tasks_repository_full_name"),
        "contribution_tasks",
        ["repository_full_name"],
    )

    op.create_table(
        "task_audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("from_state", sa.String(length=32), nullable=True),
        sa.Column("to_state", sa.String(length=32), nullable=True),
        sa.Column("actor", sa.String(length=120), nullable=False),
        sa.Column("details", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        _timestamp("created_at"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["contribution_tasks.id"],
            name=op.f("fk_task_audit_events_task_id_contribution_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_task_audit_events_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_task_audit_events")),
    )
    op.create_index(op.f("ix_task_audit_events_task_id"), "task_audit_events", ["task_id"])
    op.create_index(op.f("ix_task_audit_events_created_at"), "task_audit_events", ["created_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_task_audit_events_created_at"), table_name="task_audit_events")
    op.drop_index(op.f("ix_task_audit_events_task_id"), table_name="task_audit_events")
    op.drop_table("task_audit_events")

    op.drop_index(
        op.f("ix_contribution_tasks_repository_full_name"), table_name="contribution_tasks"
    )
    op.drop_index(op.f("ix_contribution_tasks_state"), table_name="contribution_tasks")
    op.drop_index(op.f("ix_contribution_tasks_user_id"), table_name="contribution_tasks")
    op.drop_index(op.f("ix_contribution_tasks_created_at"), table_name="contribution_tasks")
    op.drop_table("contribution_tasks")
