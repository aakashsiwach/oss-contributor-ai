"""Persist binary image artifacts separately from text patch metadata."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contribution_patch_artifacts",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("contribution_tasks.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("path", sa.String(length=300), nullable=False),
        sa.Column("media_type", sa.String(length=40), nullable=False),
        sa.Column("content_base64", sa.Text(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("task_id", "path", name="uq_contribution_patch_artifact_path"),
    )
    op.create_index(
        "ix_contribution_patch_artifacts_task_id",
        "contribution_patch_artifacts",
        ["task_id"],
    )
    op.create_index(
        "ix_contribution_patch_artifacts_user_id",
        "contribution_patch_artifacts",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_contribution_patch_artifacts_user_id", table_name="contribution_patch_artifacts"
    )
    op.drop_index(
        "ix_contribution_patch_artifacts_task_id", table_name="contribution_patch_artifacts"
    )
    op.drop_table("contribution_patch_artifacts")
