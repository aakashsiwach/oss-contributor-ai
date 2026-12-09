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
    # The old retry counter was incremented during workflow recovery, including
    # infrastructure failures. Rebuild both counters from the audit event emitted
    # immediately before each actual Coding-agent start.
    op.execute(
        """
        WITH coding_starts AS (
            SELECT task_id, COUNT(*)::integer AS attempts
            FROM task_audit_events
            WHERE event_type = 'execution_started'
            GROUP BY task_id
        )
        UPDATE contribution_tasks AS task
        SET coding_attempts_started = COALESCE(coding_starts.attempts, 0),
            retry_count = GREATEST(COALESCE(coding_starts.attempts, 0) - 1, 0)
        FROM (SELECT id, coding_attempts_started FROM contribution_tasks) AS unused
        LEFT JOIN coding_starts ON coding_starts.task_id = unused.id
        WHERE task.id = unused.id
        """
    )


def downgrade() -> None:
    op.drop_column("contribution_tasks", "coding_attempts_started")
