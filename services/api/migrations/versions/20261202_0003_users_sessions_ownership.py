"""users, github credentials, sessions; per-user saved opportunities & contexts

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-02

Existing saved opportunities and repo contexts keep ``user_id = NULL`` (the shared
list) and are not modified. Downgrade refuses to run while user-owned rows exist,
because the 0002 schema cannot represent ownership and would otherwise lose or merge data.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPPORTUNITIES = "saved_opportunities"
CONTEXTS = "repo_contexts"
OWNED = "user_id IS NOT NULL"
UNOWNED = "user_id IS NULL"


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("github_user_id", sa.BigInteger(), nullable=False),
        sa.Column("github_login", sa.String(length=100), nullable=False),
        sa.Column("avatar_url", sa.String(length=500), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("github_user_id", name=op.f("uq_users_github_user_id")),
    )
    op.create_table(
        "github_credentials",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("access_token_encrypted", sa.Text(), nullable=False),
        sa.Column("access_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("refresh_token_encrypted", sa.Text(), nullable=True),
        sa.Column("refresh_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scopes", sa.String(length=500), server_default="", nullable=False),
        _timestamp("updated_at"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_github_credentials_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_github_credentials")),
    )
    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        _timestamp("created_at"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        _timestamp("last_seen_at"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_sessions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_sessions_token_hash")),
    )
    op.create_index(op.f("ix_user_sessions_user_id"), "user_sessions", ["user_id"])
    op.create_index(op.f("ix_user_sessions_expires_at"), "user_sessions", ["expires_at"])

    with op.batch_alter_table(OPPORTUNITIES) as batch:
        batch.add_column(sa.Column("user_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            op.f("fk_saved_opportunities_user_id_users"),
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.drop_constraint(
            op.f("uq_saved_opportunities_opportunity_type_github_id"), type_="unique"
        )

    op.create_index(
        "uq_saved_opportunities_owner_object",
        OPPORTUNITIES,
        ["user_id", "opportunity_type", "github_id"],
        unique=True,
        postgresql_where=sa.text(OWNED),
        sqlite_where=sa.text(OWNED),
    )
    op.create_index(
        "uq_saved_opportunities_shared_object",
        OPPORTUNITIES,
        ["opportunity_type", "github_id"],
        unique=True,
        postgresql_where=sa.text(UNOWNED),
        sqlite_where=sa.text(UNOWNED),
    )

    with op.batch_alter_table(CONTEXTS) as batch:
        batch.add_column(sa.Column("user_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            op.f("fk_repo_contexts_user_id_users"),
            "users",
            ["user_id"],
            ["id"],
            ondelete="CASCADE",
        )
    op.create_index(op.f("ix_repo_contexts_user_id"), CONTEXTS, ["user_id"])


def downgrade() -> None:
    owned_opps = op.get_bind().scalar(
        sa.text(f"SELECT COUNT(*) FROM {OPPORTUNITIES} WHERE {OWNED}")
    )
    owned_ctx = op.get_bind().scalar(sa.text(f"SELECT COUNT(*) FROM {CONTEXTS} WHERE {OWNED}"))
    if owned_opps or owned_ctx:
        raise RuntimeError(
            "Refusing to downgrade: "
            f"{owned_opps or 0} saved opportunities and {owned_ctx or 0} contexts belong to users. "
            "Export or delete them deliberately before downgrading."
        )

    op.drop_index(op.f("ix_repo_contexts_user_id"), table_name=CONTEXTS)
    with op.batch_alter_table(CONTEXTS) as batch:
        batch.drop_constraint(op.f("fk_repo_contexts_user_id_users"), type_="foreignkey")
        batch.drop_column("user_id")

    op.drop_index("uq_saved_opportunities_shared_object", table_name=OPPORTUNITIES)
    op.drop_index("uq_saved_opportunities_owner_object", table_name=OPPORTUNITIES)
    with op.batch_alter_table(OPPORTUNITIES) as batch:
        batch.drop_constraint(op.f("fk_saved_opportunities_user_id_users"), type_="foreignkey")
        batch.drop_column("user_id")
        batch.create_unique_constraint(
            op.f("uq_saved_opportunities_opportunity_type_github_id"),
            ["opportunity_type", "github_id"],
        )

    op.drop_index(op.f("ix_user_sessions_expires_at"), table_name="user_sessions")
    op.drop_index(op.f("ix_user_sessions_user_id"), table_name="user_sessions")
    op.drop_table("user_sessions")
    op.drop_table("github_credentials")
    op.drop_table("users")
