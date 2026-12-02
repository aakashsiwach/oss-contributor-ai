"""create sandbox_workspaces

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _json_type() -> sa.JSON:
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "sandbox_workspaces",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("repository_full_name", sa.String(length=150), nullable=False),
        sa.Column("pinned_commit_sha", sa.String(length=64), nullable=False),
        sa.Column("runtime_profile", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("cleanup_status", sa.String(length=32), nullable=False),
        sa.Column("limits", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("resource_usage", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("logs_excerpt", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("destroyed_at", sa.DateTime(timezone=True), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["contribution_tasks.id"],
            name=op.f("fk_sandbox_workspaces_task_id_contribution_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_sandbox_workspaces_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandbox_workspaces")),
    )
    op.create_index(op.f("ix_sandbox_workspaces_task_id"), "sandbox_workspaces", ["task_id"])
    op.create_index(op.f("ix_sandbox_workspaces_created_at"), "sandbox_workspaces", ["created_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_sandbox_workspaces_created_at"), table_name="sandbox_workspaces")
    op.drop_index(op.f("ix_sandbox_workspaces_task_id"), table_name="sandbox_workspaces")
    op.drop_table("sandbox_workspaces")
