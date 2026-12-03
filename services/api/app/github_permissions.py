"""Least-privilege GitHub permission checks for public open-source contributions."""

import uuid

from sqlalchemy.orm import Session

from app.models import GitHubCredential


def has_public_repository_write_scope(session: Session, user_id: uuid.UUID) -> bool:
    credential = session.get(GitHubCredential, user_id)
    if credential is None:
        return False
    scopes = {
        scope.strip()
        for scope in (credential.scopes or "").replace(",", " ").split()
    }
    return bool({"public_repo", "repo"} & scopes)
