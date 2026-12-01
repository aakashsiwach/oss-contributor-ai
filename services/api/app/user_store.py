"""Persistence for users and their encrypted GitHub credentials."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.crypto import TokenCipher
from app.github_oauth import GitHubIdentity, TokenSet
from app.models import GitHubCredential, User


def upsert_user(session: Session, identity: GitHubIdentity) -> User:
    """Find the user by GitHub's numeric id (logins can be renamed) and refresh profile data."""
    user = session.scalars(
        select(User).where(User.github_user_id == identity.github_user_id)
    ).one_or_none()
    if user is None:
        user = User(github_user_id=identity.github_user_id)
        session.add(user)
    user.github_login = identity.login
    user.avatar_url = identity.avatar_url
    session.flush()
    return user


def store_credentials(
    session: Session, user: User, tokens: TokenSet, cipher: TokenCipher
) -> GitHubCredential:
    credential = session.get(GitHubCredential, user.id)
    if credential is None:
        credential = GitHubCredential(user_id=user.id)
        session.add(credential)
    credential.access_token_encrypted = cipher.encrypt(tokens.access_token)
    credential.access_token_expires_at = tokens.access_token_expires_at
    credential.refresh_token_encrypted = (
        cipher.encrypt(tokens.refresh_token) if tokens.refresh_token else None
    )
    credential.refresh_token_expires_at = tokens.refresh_token_expires_at
    credential.scopes = tokens.scopes
    session.flush()
    return credential
