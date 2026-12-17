"""Add per-repository automation policy and idempotent GitHub webhook receipts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "github_repository_automations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("repository_full_name", sa.String(length=200), nullable=False),
        sa.Column("default_branch", sa.String(length=250), server_default="main", nullable=False),
        sa.Column("ci_failure_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "issue_automation_enabled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
        sa.Column("auto_merge_enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("require_human_review", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("required_checks", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "repository_full_name", name="uq_github_repo_automation_owner"
        ),
    )
    op.create_index(
        "ix_github_repository_automations_user_id_updated_at",
        "github_repository_automations",
        ["user_id", "updated_at"],
    )
    op.create_table(
        "github_webhook_deliveries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("delivery_id", sa.String(length=100), nullable=False),
        sa.Column("event_name", sa.String(length=80), nullable=False),
        sa.Column("action", sa.String(length=80), nullable=True),
        sa.Column("repository_full_name", sa.String(length=200), nullable=True),
        sa.Column("installation_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "processing_status", sa.String(length=16), server_default="accepted", nullable=False
        ),
        sa.Column("queued_jobs", sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "processing_status IN ('accepted', 'ignored', 'failed')",
            name="github_webhook_processing_status",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("delivery_id"),
    )
    op.create_index(
        "ix_github_webhook_deliveries_repository_full_name_received_at",
        "github_webhook_deliveries",
        ["repository_full_name", "received_at"],
    )
    op.create_index(
        "ix_github_webhook_deliveries_event_name_received_at",
        "github_webhook_deliveries",
        ["event_name", "received_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_github_webhook_deliveries_event_name_received_at",
        table_name="github_webhook_deliveries",
    )
    op.drop_index(
        "ix_github_webhook_deliveries_repository_full_name_received_at",
        table_name="github_webhook_deliveries",
    )
    op.drop_table("github_webhook_deliveries")
    op.drop_index(
        "ix_github_repository_automations_user_id_updated_at",
        table_name="github_repository_automations",
    )
    op.drop_table("github_repository_automations")
