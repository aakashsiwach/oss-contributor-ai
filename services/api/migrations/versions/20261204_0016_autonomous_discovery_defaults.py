"""Enable recurring autonomous discovery and workflow handoff by default.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # New workspaces inherit enabled automation. Existing workspaces are
    # activated idempotently when their completed setup is verified.
    with op.batch_alter_table("user_preferences") as batch_op:
        batch_op.alter_column(
            "schedule_enabled",
            existing_type=sa.Boolean(),
            server_default=sa.true(),
        )
        batch_op.alter_column(
            "autonomous_workflow_enabled",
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
        batch_op.alter_column(
            "autonomous_workflow_enabled",
            existing_type=sa.Boolean(),
            server_default=sa.false(),
        )
