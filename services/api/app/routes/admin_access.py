"""Owner-controlled portal access approvals."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth as auth_core
from app.db import get_db_session
from app.models import User

router = APIRouter(prefix="/api/v1/admin/access", tags=["admin-access"])
DbSession = Annotated[Session, Depends(get_db_session)]
CurrentUser = Annotated[User, Depends(auth_core.require_user)]


def require_admin(user: CurrentUser) -> User:
    if not user.is_admin or user.access_status != "approved":
        raise HTTPException(status_code=403, detail="Administrator approval required.")
    return user


AdminUser = Annotated[User, Depends(require_admin)]


class AccessDecision(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")


@router.get("/requests")
def list_access_requests(_: AdminUser, session: DbSession) -> dict:
    users = session.scalars(
        select(User).where(User.access_status == "pending").order_by(User.created_at.asc())
    ).all()
    return {
        "items": [
            {
                "id": str(user.id),
                "github_login": user.github_login,
                "avatar_url": user.avatar_url,
                "created_at": user.created_at.isoformat(),
            }
            for user in users
        ]
    }


@router.post("/requests/{user_id}")
def decide_access(
    user_id: UUID,
    payload: AccessDecision,
    request: Request,
    _admin: AdminUser,
    session: DbSession,
) -> dict:
    auth_core.enforce_csrf(request, auth_core.get_settings(request))
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.is_admin:
        raise HTTPException(status_code=409, detail="Administrator access cannot be changed here.")
    user.access_status = "approved" if payload.action == "approve" else "rejected"
    session.commit()
    return {
        "id": str(user.id),
        "github_login": user.github_login,
        "access_status": user.access_status,
    }
