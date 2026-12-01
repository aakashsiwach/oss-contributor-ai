"""create repo contexts

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "repo_contexts"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("opportunity_id", sa.Uuid(), nullable=True),
        sa.Column("repository_full_name", sa.String(length=150), nullable=False),
        sa.Column("github_url", sa.String(length=500), nullable=False),
        sa.Column("ref_requested", sa.String(length=120), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="ready", nullable=False),
        sa.Column("trust_warning", sa.Text(), nullable=False),
        sa.Column("osv_status", sa.String(length=32), nullable=False),
        sa.Column(
            "detected_stack",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "repo_map",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
        sa.Column(
            "project_docs",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "dependencies",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
        sa.Column(
            "vulnerabilities",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            server_default=sa.text("'[]'"),
            nullable=False,
        ),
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
        sa.ForeignKeyConstraint(
            ["opportunity_id"],
            ["saved_opportunities.id"],
            name=op.f("fk_repo_contexts_opportunity_id_saved_opportunities"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_repo_contexts")),
    )
    op.create_index(op.f("ix_repo_contexts_created_at"), TABLE, ["created_at"])
    op.create_index(
        op.f("ix_repo_contexts_repository_full_name"),
        TABLE,
        ["repository_full_name"],
    )
    op.create_index(op.f("ix_repo_contexts_opportunity_id"), TABLE, ["opportunity_id"])


def downgrade() -> None:
    op.drop_index(op.f("ix_repo_contexts_opportunity_id"), table_name=TABLE)
    op.drop_index(op.f("ix_repo_contexts_repository_full_name"), table_name=TABLE)
    op.drop_index(op.f("ix_repo_contexts_created_at"), table_name=TABLE)
    op.drop_table(TABLE)
