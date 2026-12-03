"""add durable single-task GitHub submission claims

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contribution_submission_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="in_progress", nullable=False),
        sa.Column("attempt_count", sa.Integer(), server_default="1", nullable=False),
        sa.Column("patch_sha256", sa.String(length=64), nullable=False),
        sa.Column("branch_name", sa.String(length=160), nullable=False),
        sa.Column("fork_full_name", sa.String(length=200), nullable=True),
        sa.Column("pr_number", sa.Integer(), nullable=True),
        sa.Column("pr_url", sa.String(length=500), nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "status IN ('in_progress', 'completed', 'failed')",
            name=op.f("ck_contribution_submission_attempts_submission_attempt_status"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["contribution_tasks.id"],
            name=op.f("fk_contribution_submission_attempts_task_id_contribution_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_contribution_submission_attempts_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contribution_submission_attempts")),
        sa.UniqueConstraint("task_id", name="uq_contribution_submission_attempt_task"),
    )
    op.create_index(
        op.f("ix_contribution_submission_attempts_status_lease_until"),
        "contribution_submission_attempts",
        ["status", "lease_until"],
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_contribution_submission_attempts_status_lease_until"),
        table_name="contribution_submission_attempts",
    )
    op.drop_table("contribution_submission_attempts")
