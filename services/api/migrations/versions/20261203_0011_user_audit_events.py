"""Create user_audit_events for user-initiated external writes (e.g. GitHub issues).

Additive only: a new table with no backfill. Downgrade drops the table and its
audit rows, so export them first if they must be retained.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("target", sa.String(length=300), nullable=False),
        sa.Column(
            "details",
            sa.JSON().with_variant(JSONB(), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_audit_events_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_audit_events")),
    )
    op.create_index(op.f("ix_user_audit_events_user_id"), "user_audit_events", ["user_id"])
    op.create_index(op.f("ix_user_audit_events_created_at"), "user_audit_events", ["created_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_user_audit_events_created_at"), table_name="user_audit_events")
    op.drop_index(op.f("ix_user_audit_events_user_id"), table_name="user_audit_events")
    op.drop_table("user_audit_events")
