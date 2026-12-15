"""User-scoped MCP personal access token management."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import enforce_csrf, hash_token, require_user
from app.db import get_db_session
from app.models import MCPAccessToken, User, UserAuditEvent

router = APIRouter(prefix="/api/v1/mcp", tags=["mcp"])
DbSession = Annotated[Session, Depends(get_db_session)]
Owner = Annotated[User, Depends(require_user)]
MCP_SCOPE_VALUES = {
    "tasks:read",
    "tasks:write",
    "repository:read",
    "ci:read",
    "workflow:run",
    "workflow:control",
    "tasks:approve",
    "github:write",
    "executor:write",
}


class MCPTokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    scopes: list[
        Literal[
            "tasks:read",
            "tasks:write",
            "repository:read",
            "ci:read",
            "workflow:run",
            "workflow:control",
            "tasks:approve",
            "github:write",
            "executor:write",
        ]
    ] = Field(
        default_factory=lambda: ["tasks:read", "repository:read", "ci:read"],
        max_length=9,
    )
    expires_in_days: int = Field(default=30, ge=1, le=90)


def _token_response(token: MCPAccessToken) -> dict[str, object]:
    return {
        "id": str(token.id),
        "name": token.name,
        "scopes": list(token.scopes or []),
        "created_at": token.created_at.isoformat(),
        "expires_at": token.expires_at.isoformat(),
        "last_used_at": token.last_used_at.isoformat() if token.last_used_at else None,
        "revoked_at": token.revoked_at.isoformat() if token.revoked_at else None,
    }


@router.get("/tokens")
def list_mcp_tokens(session: DbSession, owner: Owner) -> dict[str, object]:
    if owner.access_status != "approved":
        raise HTTPException(status_code=403, detail="Portal access is not approved.")
    tokens = list(
        session.scalars(
            select(MCPAccessToken)
            .where(MCPAccessToken.user_id == owner.id)
            .order_by(MCPAccessToken.created_at.desc())
            .limit(25)
        )
    )
    return {"items": [_token_response(token) for token in tokens]}


@router.post("/tokens", status_code=status.HTTP_201_CREATED)
def create_mcp_token(
    payload: MCPTokenCreate,
    request: Request,
    session: DbSession,
    owner: Owner,
) -> dict[str, object]:
    enforce_csrf(request, request.app.state.settings)
    name = " ".join(payload.name.split())
    scopes = list(dict.fromkeys(payload.scopes))
    if not scopes or any(scope not in MCP_SCOPE_VALUES for scope in scopes):
        raise HTTPException(status_code=422, detail="Select at least one supported MCP permission.")

    if owner.access_status != "approved":
        raise HTTPException(status_code=403, detail="Portal access is not approved.")
    active_count = session.scalar(
        select(func.count())
        .select_from(MCPAccessToken)
        .where(
            MCPAccessToken.user_id == owner.id,
            MCPAccessToken.revoked_at.is_(None),
            MCPAccessToken.expires_at > datetime.now(UTC),
        )
    )
    if int(active_count or 0) >= 5:
        raise HTTPException(
            status_code=409, detail="Revoke an existing MCP token before creating another."
        )

    raw_token = "ossmcp_" + secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    row = MCPAccessToken(
        id=uuid.uuid4(),
        user_id=owner.id,
        token_hash=hash_token(raw_token),
        name=name,
        scopes=scopes,
        created_at=now,
        expires_at=now + timedelta(days=payload.expires_in_days),
    )
    session.add(row)
    session.add(
        UserAuditEvent(
            user_id=owner.id,
            action="mcp_token_created",
            outcome="succeeded",
            target=name,
            details={
                "token_id": str(row.id),
                "scopes": scopes,
                "expires_at": row.expires_at.isoformat(),
            },
        )
    )
    session.commit()
    session.refresh(row)
    # The raw token is returned exactly once. Only its SHA-256 hash is stored.
    return {**_token_response(row), "token": raw_token}


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_mcp_token(
    token_id: uuid.UUID,
    request: Request,
    session: DbSession,
    owner: Owner,
) -> None:
    enforce_csrf(request, request.app.state.settings)
    row = session.scalars(
        select(MCPAccessToken).where(
            MCPAccessToken.id == token_id,
            MCPAccessToken.user_id == owner.id,
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="MCP token not found.")
    if owner.access_status != "approved":
        raise HTTPException(status_code=403, detail="Portal access is not approved.")
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        session.add(
            UserAuditEvent(
                user_id=owner.id,
                action="mcp_token_revoked",
                outcome="succeeded",
                target=row.name,
                details={"token_id": str(row.id)},
            )
        )
        session.commit()
