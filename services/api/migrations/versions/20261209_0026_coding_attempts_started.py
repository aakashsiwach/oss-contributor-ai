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
        UPDATE contribution_tasks
        SET coding_attempts_started = (
                SELECT COUNT(*)
                FROM task_audit_events
                WHERE task_audit_events.task_id = contribution_tasks.id
                  AND task_audit_events.event_type = 'execution_started'
            ),
            retry_count = CASE
                WHEN (
                    SELECT COUNT(*)
                    FROM task_audit_events
                    WHERE task_audit_events.task_id = contribution_tasks.id
                      AND task_audit_events.event_type = 'execution_started'
                ) > 0 THEN (
                    SELECT COUNT(*) - 1
                    FROM task_audit_events
                    WHERE task_audit_events.task_id = contribution_tasks.id
                      AND task_audit_events.event_type = 'execution_started'
                )
                ELSE 0
            END
        """
    )


def downgrade() -> None:
    op.drop_column("contribution_tasks", "coding_attempts_started")
