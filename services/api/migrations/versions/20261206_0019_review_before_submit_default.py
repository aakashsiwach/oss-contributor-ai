"""Require explicit opt-in to autonomous pull request submission.

Revision 0013 gave every existing profile ``autonomous_pr_submission`` through a server
default, so a stored value does not show that the user chose it. Reset all profiles to
``review_before_submit``; users who want autonomous submission select it again.
``updated_at`` is left alone so verified agent test runs stay current.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _set_default(policy: str) -> None:
    with op.batch_alter_table("user_agent_profiles") as batch_op:
        batch_op.alter_column(
            "autonomy_policy",
            existing_type=sa.String(length=40),
            existing_nullable=False,
            server_default=policy,
        )


def upgrade() -> None:
    _set_default("review_before_submit")
    op.execute("UPDATE user_agent_profiles SET autonomy_policy = 'review_before_submit'")


def downgrade() -> None:
    # Restores only the column default; never re-enables autonomous writes for a user.
    _set_default("autonomous_pr_submission")
