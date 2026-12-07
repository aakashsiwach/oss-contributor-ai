"""Add a user-configurable fallback coding agent to agent profiles."""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_agent_profiles",
        sa.Column(
            "fallback_agent",
            sa.String(length=32),
            nullable=False,
            server_default="openhands",
        ),
    )


def downgrade() -> None:
    op.drop_column("user_agent_profiles", "fallback_agent")
