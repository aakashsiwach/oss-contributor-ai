"""Add opt-in self-repository CI monitoring and repair preferences."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user_preferences",
        sa.Column("ci_monitor_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "user_preferences",
        sa.Column("ci_repair_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "user_preferences",
        sa.Column(
            "ci_monitor_cron",
            sa.String(length=64),
            nullable=False,
            server_default="30 17 * * *",
        ),
    )


def downgrade() -> None:
    op.drop_column("user_preferences", "ci_monitor_cron")
    op.drop_column("user_preferences", "ci_repair_enabled")
    op.drop_column("user_preferences", "ci_monitor_enabled")
