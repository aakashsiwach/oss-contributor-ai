"""Build GitHub API clients using only the authenticated user's OAuth credential."""

import uuid

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app import auth as auth_core
from app.github_client import GitHubClient
from app.models import User
from app.routes.connected_github import _access_token


def get_user_github_client(
    request: Request,
    session: Session,
    user_id: uuid.UUID | None,
) -> GitHubClient:
    """Return a client scoped to the current user's GitHub OAuth token.

    Admins use their own GitHub identity and therefore can access repositories
    their GitHub account is authorized to access. Other users never inherit an
    admin's or server-wide token.
    """
    if user_id is None:
        raise HTTPException(status_code=401, detail="Sign in with GitHub to access repositories.")
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Authenticated GitHub user was not found.")
    settings = auth_core.get_settings(request)
    token = _access_token(request, user, session)
    return GitHubClient(
        http_client=getattr(request.app.state, "http_client", None),
        api_url=settings.github_api_url,
        token=token,
        timeout_seconds=settings.github_timeout_seconds,
        # Skip the shared cooldown while Redis is known to be down, so each GitHub call
        # does not wait on a Redis timeout; the rate limiter re-probes and restores it.
        redis_client=getattr(request.app.state, "redis_client", None)
        if getattr(request.app.state, "redis_available", False)
        else None,
    )
