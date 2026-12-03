"""add setup-time contribution submission autonomy policy

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user_agent_profiles",
        sa.Column(
            "autonomy_policy",
            sa.String(length=40),
            server_default="autonomous_pr_submission",
            nullable=False,
        ),
    )
    # SQLite cannot ALTER TABLE to add a CHECK constraint directly. Batch mode
    # uses Alembic's copy-and-move strategy on SQLite and native ALTER elsewhere.
    with op.batch_alter_table("user_agent_profiles") as batch_op:
        batch_op.create_check_constraint(
            op.f("ck_user_agent_profiles_agent_autonomy_policy"),
            "autonomy_policy IN ('review_before_submit', 'autonomous_pr_submission')",
        )


def downgrade() -> None:
    with op.batch_alter_table("user_agent_profiles") as batch_op:
        batch_op.drop_constraint(
            op.f("ck_user_agent_profiles_agent_autonomy_policy"),
            type_="check",
        )
    op.drop_column("user_agent_profiles", "autonomy_policy")
