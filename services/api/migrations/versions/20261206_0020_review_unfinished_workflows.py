"""Apply review-before-submit to workflows that have not finished.

Revision 0019 reset agent profiles, but each workflow keeps the policy it started with.
Unfinished workflows, including failed ones that can be retried, could therefore still
open a pull request under the inherited autonomous default.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE contribution_workflows SET autonomy_policy = 'review_before_submit' "
        "WHERE status <> 'completed'"
    )


def downgrade() -> None:
    """Data-only change: never re-enable autonomous writes."""
