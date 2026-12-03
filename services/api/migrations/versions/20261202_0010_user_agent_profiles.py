"""Create user-owned agent profiles and metadata-only test run history."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    json_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "user_agent_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=200), nullable=True),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("allowed_tools", json_type, nullable=False),
        sa.Column("context_budget", sa.Integer(), nullable=False, server_default="16000"),
        sa.Column("max_output_tokens", sa.Integer(), nullable=False, server_default="2048"),
        sa.Column("max_wall_seconds", sa.Integer(), nullable=False, server_default="60"),
        sa.Column("max_cost_usd", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("fallback_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "role", name="uq_user_agent_profile_role"),
    )
    op.create_index("ix_user_agent_profiles_user_id", "user_agent_profiles", ["user_id"])

    op.create_table(
        "user_agent_runs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("profile_id", sa.Uuid(), nullable=True),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=True),
        sa.Column("model", sa.String(length=200), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("error_code", sa.String(length=48), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["profile_id"], ["user_agent_profiles.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_user_agent_runs_user_id_created_at",
        "user_agent_runs",
        ["user_id", "created_at"],
    )
    op.create_index(
        "ix_user_agent_runs_profile_id_created_at",
        "user_agent_runs",
        ["profile_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_user_agent_runs_profile_id_created_at", table_name="user_agent_runs")
    op.drop_index("ix_user_agent_runs_user_id_created_at", table_name="user_agent_runs")
    op.drop_table("user_agent_runs")
    op.drop_index("ix_user_agent_profiles_user_id", table_name="user_agent_profiles")
    op.drop_table("user_agent_profiles")
