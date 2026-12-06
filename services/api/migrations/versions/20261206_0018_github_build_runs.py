"""Persist GitHub Actions workflow run snapshots.

Revision ID: 0018
Revises: 0017
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "github_build_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("repository_full_name", sa.String(200), nullable=False),
        sa.Column("workflow_run_id", sa.BigInteger(), nullable=False),
        sa.Column("workflow_name", sa.String(250), nullable=False),
        sa.Column("branch_name", sa.String(250)),
        sa.Column("head_sha", sa.String(64)),
        sa.Column("event", sa.String(80)),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("conclusion", sa.String(32)),
        sa.Column("html_url", sa.String(500), nullable=False),
        sa.Column("run_number", sa.Integer()),
        sa.Column("run_attempt", sa.Integer()),
        sa.Column("upstream_created_at", sa.DateTime(timezone=True)),
        sa.Column("upstream_updated_at", sa.DateTime(timezone=True)),
        sa.Column("snapshot", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.UniqueConstraint(
            "user_id", "repository_full_name", "workflow_run_id", name="uq_github_build_run_owner"
        ),
    )
    op.create_index(
        "ix_github_build_runs_user_id_updated_at", "github_build_runs", ["user_id", "updated_at"]
    )
    op.create_index(
        "ix_github_build_runs_repository_full_name_created_at",
        "github_build_runs",
        ["repository_full_name", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_github_build_runs_repository_full_name_created_at", table_name="github_build_runs"
    )
    op.drop_index("ix_github_build_runs_user_id_updated_at", table_name="github_build_runs")
    op.drop_table("github_build_runs")
