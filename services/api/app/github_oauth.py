"""GitHub web application flow (authorization code + PKCE) for GitHub App user tokens."""

import base64
import hashlib
import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import AuthSettings

logger = logging.getLogger(__name__)

USER_AGENT = "oss-contributor-ai-api/0.1.0"


class OAuthError(Exception):
    """Sign-in failed. ``code`` is a short, safe identifier shown to the frontend."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class PendingLogin:
    state: str
    code_verifier: str


@dataclass(frozen=True)
class TokenSet:
    access_token: str = field(repr=False)
    access_token_expires_at: datetime | None
    refresh_token: str | None = field(repr=False)
    refresh_token_expires_at: datetime | None
    scopes: str


@dataclass(frozen=True)
class GitHubIdentity:
    github_user_id: int
    login: str
    avatar_url: str | None


def new_pending_login() -> PendingLogin:
    return PendingLogin(state=secrets.token_urlsafe(32), code_verifier=secrets.token_urlsafe(64))


def code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(
    auth: AuthSettings,
    pending: PendingLogin,
    *,
    write_access: bool = False,
) -> str:
    # Sign-in needs only profile identity. Public repository write permission is
    # requested separately when the user chooses to enable contribution writes.
    scopes = "read:user public_repo" if write_access else "read:user"
    query = urlencode(
        {
            "client_id": auth.client_id,
            "redirect_uri": auth.redirect_uri,
            "scope": scopes,
            "state": pending.state,
            "code_challenge": code_challenge(pending.code_verifier),
            "code_challenge_method": "S256",
            "allow_signup": "true",
        }
    )
    return f"{auth.oauth_url}/login/oauth/authorize?{query}"


def _expiry(seconds: Any, now: datetime) -> datetime | None:
    try:
        value = int(seconds)
    except (TypeError, ValueError):
        return None
    return now + timedelta(seconds=value) if value > 0 else None


def exchange_code(
    client: httpx.Client, auth: AuthSettings, code: str, pending: PendingLogin
) -> TokenSet:
    """Exchange the authorization code for user tokens. Never logs token values."""
    try:
        response = client.post(
            f"{auth.oauth_url}/login/oauth/access_token",
            data={
                "client_id": auth.client_id,
                "client_secret": auth.client_secret,
                "code": code,
                "redirect_uri": auth.redirect_uri,
                "code_verifier": pending.code_verifier,
            },
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        )
    except httpx.HTTPError as exc:
        logger.warning("GitHub token exchange transport failure: %s", type(exc).__name__)
        raise OAuthError("github_unavailable") from exc

    payload = _json_object(response)
    if response.is_error or "error" in payload or not payload.get("access_token"):
        # GitHub's error codes (e.g. bad_verification_code) are safe to log.
        logger.warning(
            "GitHub token exchange rejected (status=%d, error=%s)",
            response.status_code,
            str(payload.get("error", "missing_token"))[:50],
        )
        raise OAuthError("exchange_failed")

    now = datetime.now(UTC)
    return TokenSet(
        access_token=str(payload["access_token"]),
        access_token_expires_at=_expiry(payload.get("expires_in"), now),
        refresh_token=str(payload["refresh_token"]) if payload.get("refresh_token") else None,
        refresh_token_expires_at=_expiry(payload.get("refresh_token_expires_in"), now),
        scopes=str(payload.get("scope") or "")[:500],
    )


def fetch_identity(client: httpx.Client, api_url: str, access_token: str) -> GitHubIdentity:
    try:
        response = client.get(
            f"{api_url}/user",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {access_token}",
                "User-Agent": USER_AGENT,
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
    except httpx.HTTPError as exc:
        logger.warning("GitHub /user transport failure: %s", type(exc).__name__)
        raise OAuthError("github_unavailable") from exc

    payload = _json_object(response)
    if response.is_error:
        logger.warning("GitHub /user failed (status=%d)", response.status_code)
        raise OAuthError("identity_failed")
    try:
        user_id = int(payload["id"])
        login = str(payload["login"])
    except (KeyError, TypeError, ValueError) as exc:
        raise OAuthError("identity_failed") from exc
    if user_id <= 0 or not login or len(login) > 100:
        raise OAuthError("identity_failed")
    avatar = payload.get("avatar_url")
    avatar_url = avatar if isinstance(avatar, str) and avatar.startswith("https://") else None
    return GitHubIdentity(github_user_id=user_id, login=login, avatar_url=avatar_url)


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}
