"""Add query indexes for owner-scoped repository quality insights.

Revision ID: 0017
Revises: 0016
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_repo_contexts_user_created", "repo_contexts", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_repo_contexts_user_created", table_name="repo_contexts")
