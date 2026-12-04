"""Enable recurring autonomous discovery and workflow handoff by default.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing preference rows receive the enabled value as part of this
    # non-null column addition; newly created rows inherit the same default.
    op.add_column(
        "user_preferences",
        sa.Column(
            "autonomous_workflow_enabled",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
    )
    with op.batch_alter_table("user_preferences") as batch_op:
        batch_op.alter_column(
            "schedule_enabled",
            existing_type=sa.Boolean(),
            server_default=sa.true(),
        )


def downgrade() -> None:
    with op.batch_alter_table("user_preferences") as batch_op:
        batch_op.alter_column(
            "schedule_enabled",
            existing_type=sa.Boolean(),
            server_default=sa.false(),
        )
    op.drop_column("user_preferences", "autonomous_workflow_enabled")
