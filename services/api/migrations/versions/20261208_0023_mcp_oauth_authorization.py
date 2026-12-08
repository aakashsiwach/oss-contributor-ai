"""Add ChatGPT-compatible MCP OAuth clients, authorization codes and refresh tokens.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "mcp_access_tokens", sa.Column("oauth_client_id", sa.String(length=128), nullable=True)
    )
    op.add_column("mcp_access_tokens", sa.Column("resource", sa.String(length=512), nullable=True))
    op.add_column(
        "mcp_access_tokens", sa.Column("refresh_token_hash", sa.String(length=64), nullable=True)
    )
    op.add_column(
        "mcp_access_tokens",
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_mcp_access_tokens_refresh_token_hash",
        "mcp_access_tokens",
        ["refresh_token_hash"],
        unique=True,
    )

    op.create_table(
        "mcp_oauth_clients",
        sa.Column("client_id", sa.String(length=128), nullable=False),
        sa.Column("client_name", sa.String(length=100), nullable=False),
        sa.Column("redirect_uris", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("grant_types", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("response_types", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("client_id"),
    )

    op.create_table(
        "mcp_authorization_codes",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=128), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("redirect_uri", sa.String(length=2048), nullable=False),
        sa.Column("code_challenge", sa.String(length=128), nullable=False),
        sa.Column("scopes", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("resource", sa.String(length=512), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["client_id"], ["mcp_oauth_clients.client_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code_hash", name="uq_mcp_authorization_codes_code_hash"),
    )
    op.create_index(
        "ix_mcp_authorization_codes_client_id", "mcp_authorization_codes", ["client_id"]
    )
    op.create_index("ix_mcp_authorization_codes_user_id", "mcp_authorization_codes", ["user_id"])
    op.create_index(
        "ix_mcp_authorization_codes_expires_at", "mcp_authorization_codes", ["expires_at"]
    )


def downgrade() -> None:
    op.drop_table("mcp_authorization_codes")
    op.drop_table("mcp_oauth_clients")
    op.drop_index("ix_mcp_access_tokens_refresh_token_hash", table_name="mcp_access_tokens")
    op.drop_column("mcp_access_tokens", "refresh_expires_at")
    op.drop_column("mcp_access_tokens", "refresh_token_hash")
    op.drop_column("mcp_access_tokens", "resource")
    op.drop_column("mcp_access_tokens", "oauth_client_id")
