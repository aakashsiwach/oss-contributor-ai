"""create sandbox_usage_ledger table for free-tier Hobby quota guardrails

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "sandbox_usage_ledger",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("period_month", sa.String(length=7), nullable=False),
        sa.Column("provider", sa.String(length=32), server_default="vercel", nullable=False),
        sa.Column("active_cpu_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("wall_duration_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("memory_mb", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "telemetry_source",
            sa.String(length=32),
            server_default="estimated",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_sandbox_usage_ledger_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["sandbox_workspaces.id"],
            name=op.f("fk_sandbox_usage_ledger_workspace_id_sandbox_workspaces"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sandbox_usage_ledger")),
    )
    op.create_index(
        op.f("ix_sandbox_usage_ledger_period_month"),
        "sandbox_usage_ledger",
        ["period_month"],
    )
    op.create_index(
        op.f("ix_sandbox_usage_ledger_user_id_period_month"),
        "sandbox_usage_ledger",
        ["user_id", "period_month"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_sandbox_usage_ledger_user_id_period_month"),
        table_name="sandbox_usage_ledger",
    )
    op.drop_index(
        op.f("ix_sandbox_usage_ledger_period_month"),
        table_name="sandbox_usage_ledger",
    )
    op.drop_table("sandbox_usage_ledger")
