"""Track actual coding executions independently from retry count."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "contribution_tasks",
        sa.Column(
            "coding_attempts_started",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    # Before this migration retry_count was incremented during workflow recovery.
    # A task with a plan and N recorded retries has had at least N + 1 coding starts;
    # tasks without a plan have not entered the coding stage.
    op.execute(
        """
        UPDATE contribution_tasks
        SET coding_attempts_started = CASE
            WHEN execution_plan IS NOT NULL THEN retry_count + 1
            ELSE 0
        END
        """
    )


def downgrade() -> None:
    op.drop_column("contribution_tasks", "coding_attempts_started")
