"""add durable contribution workflow and stage-run records

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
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
    op.create_table(
        "contribution_workflows",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=24), server_default="queued", nullable=False),
        sa.Column("current_stage", sa.String(length=32), server_default="Discover", nullable=False),
        sa.Column(
            "autonomy_policy",
            sa.String(length=40),
            server_default="review_before_submit",
            nullable=False,
        ),
        sa.Column("policy_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("pause_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default="2", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        _timestamp("started_at", nullable=True),
        _timestamp("ended_at", nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'paused', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_contribution_workflows_workflow_status"),
        ),
        sa.CheckConstraint(
            "autonomy_policy IN ('review_before_submit', 'autonomous_pr_submission')",
            name=op.f("ck_contribution_workflows_workflow_autonomy_policy"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["contribution_tasks.id"],
            name=op.f("fk_contribution_workflows_task_id_contribution_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_contribution_workflows_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_contribution_workflows")),
        sa.UniqueConstraint("task_id", name=op.f("uq_contribution_workflows_task_id")),
        sa.UniqueConstraint(
            "correlation_id", name=op.f("uq_contribution_workflows_correlation_id")
        ),
    )
    op.create_index(
        op.f("ix_contribution_workflows_user_id_status"),
        "contribution_workflows",
        ["user_id", "status"],
    )
    op.create_index(
        op.f("ix_contribution_workflows_created_at"), "contribution_workflows", ["created_at"]
    )

    op.create_table(
        "workflow_stage_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("stage_name", sa.String(length=32), nullable=False),
        sa.Column("stage_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
        sa.Column("status", sa.String(length=24), server_default="queued", nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("input_data", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("output_data", _json_type(), nullable=True),
        sa.Column("evidence", _json_type(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        _timestamp("started_at", nullable=True),
        _timestamp("ended_at", nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.CheckConstraint(
            "stage_name IN ('Discover', 'Understand', 'Qualify', 'Plan', 'Develop', 'Test', 'Submit PR', 'Track contribution')",
            name=op.f("ck_workflow_stage_runs_workflow_stage_name"),
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'skipped', 'cancelled')",
            name=op.f("ck_workflow_stage_runs_workflow_stage_status"),
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["contribution_workflows.id"],
            name=op.f("fk_workflow_stage_runs_workflow_id_contribution_workflows"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_stage_runs")),
        sa.UniqueConstraint(
            "workflow_id",
            "stage_name",
            "attempt",
            name="uq_workflow_stage_attempt",
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_workflow_stage_idempotency_key"),
    )
    op.create_index(
        op.f("ix_workflow_stage_runs_workflow_id_created_at"),
        "workflow_stage_runs",
        ["workflow_id", "created_at"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "workflow_stage_runs" in tables:
        index_names = {
            index["name"] for index in sa.inspect(bind).get_indexes("workflow_stage_runs")
        }
        stage_index = op.f("ix_workflow_stage_runs_workflow_id_created_at")
        if stage_index in index_names:
            op.drop_index(stage_index, table_name="workflow_stage_runs")
        op.drop_table("workflow_stage_runs")

    tables = set(sa.inspect(bind).get_table_names())
    if "contribution_workflows" in tables:
        index_names = {
            index["name"] for index in sa.inspect(bind).get_indexes("contribution_workflows")
        }
        for index_name in (
            op.f("ix_contribution_workflows_created_at"),
            op.f("ix_contribution_workflows_user_id_status"),
        ):
            if index_name in index_names:
                op.drop_index(index_name, table_name="contribution_workflows")
        op.drop_table("contribution_workflows")
