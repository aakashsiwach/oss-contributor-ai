"""Enable recurring autonomous discovery and workflow handoff for new preferences.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "user_preferences",
        "schedule_enabled",
        server_default=op.inline_literal(True),
    )
    op.alter_column(
        "user_preferences",
        "autonomous_workflow_enabled",
        server_default=op.inline_literal(True),
    )


def downgrade() -> None:
    op.alter_column(
        "user_preferences",
        "schedule_enabled",
        server_default=op.inline_literal(False),
    )
    op.alter_column(
        "user_preferences",
        "autonomous_workflow_enabled",
        server_default=op.inline_literal(False),
    )
