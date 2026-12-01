"""create saved opportunities

Revision ID: 0001
Revises:
Create Date: 2026-12-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "saved_opportunities"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_type", sa.String(length=20), nullable=False),
        sa.Column("github_id", sa.BigInteger(), nullable=False),
        sa.Column("github_url", sa.String(length=500), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("repository_full_name", sa.String(length=150), nullable=False),
        sa.Column("issue_number", sa.Integer(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("language", sa.String(length=100), nullable=True),
        sa.Column(
            "labels",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=20), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(opportunity_type = 'issue' AND issue_number IS NOT NULL)"
            " OR (opportunity_type = 'repository' AND issue_number IS NULL)",
            name=op.f("ck_saved_opportunities_issue_number_matches_type"),
        ),
        sa.CheckConstraint(
            "opportunity_type IN ('repository', 'issue')",
            name=op.f("ck_saved_opportunities_opportunity_type"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_opportunities")),
        sa.UniqueConstraint(
            "opportunity_type",
            "github_id",
            name=op.f("uq_saved_opportunities_opportunity_type_github_id"),
        ),
    )
    op.create_index(op.f("ix_saved_opportunities_created_at"), TABLE, ["created_at"])
    op.create_index(
        op.f("ix_saved_opportunities_repository_full_name"),
        TABLE,
        ["repository_full_name"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_saved_opportunities_repository_full_name"), table_name=TABLE)
    op.drop_index(op.f("ix_saved_opportunities_created_at"), table_name=TABLE)
    op.drop_table(TABLE)
