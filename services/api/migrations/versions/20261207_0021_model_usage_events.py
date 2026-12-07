"""Add per-user content-free model usage accounting.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_usage_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("task_id", sa.Uuid(), nullable=True),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("agent_role", sa.String(length=40), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("served_provider", sa.String(length=64), nullable=True),
        sa.Column("requested_model", sa.String(length=200), nullable=True),
        sa.Column("served_model", sa.String(length=200), nullable=True),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Float(), nullable=True),
        sa.Column("cost_source", sa.String(length=24), server_default="unknown", nullable=False),
        sa.Column("latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("fallback_used", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('completed', 'failed', 'cancelled')", name="model_usage_status"
        ),
        sa.CheckConstraint(
            "cost_source IN ('provider_reported', 'estimated', 'unknown')",
            name="model_usage_cost_source",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workflow_id"], ["contribution_workflows.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["task_id"], ["contribution_tasks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["profile_id"], ["user_agent_profiles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_model_usage_events_user_id_created_at", "model_usage_events", ["user_id", "created_at"]
    )
    op.create_index(
        "ix_model_usage_events_provider_created_at",
        "model_usage_events",
        ["provider", "created_at"],
    )
    op.create_index(
        "ix_model_usage_events_task_id_created_at", "model_usage_events", ["task_id", "created_at"]
    )
    op.create_index(
        "ix_model_usage_events_workflow_id_created_at",
        "model_usage_events",
        ["workflow_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("model_usage_events")
