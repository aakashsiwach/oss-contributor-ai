"""Authenticated GitHub connector endpoints for a user's own repositories.

All GitHub calls are made server-side with the encrypted per-user credential. Tokens
are never returned to the browser or passed to repository execution environments.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app import auth as auth_core
from app.config import Settings
from app.crypto import DecryptionError, TokenCipher
from app.db import get_db_session
from app.models import GitHubCredential, User, UserAuditEvent

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/github/connected", tags=["github-connector"])
USER_AGENT = "oss-contributor-ai-api/0.1.0"
API_VERSION = "2022-11-28"
DbSession = Annotated[Session, Depends(get_db_session)]
CurrentUser = Annotated[User, Depends(auth_core.require_user)]


def _cipher(request: Request, settings: Settings) -> TokenCipher:
    cipher = getattr(request.app.state, "token_cipher", None)
    return cipher if cipher is not None else TokenCipher(settings.auth.token_encryption_keys)


def _access_token(request: Request, user: User, session: Session) -> str:
    settings: Settings = auth_core.get_settings(request)
    if not settings.auth.configured:
        raise HTTPException(status_code=503, detail="GitHub sign-in is not configured.")
    credential = session.get(GitHubCredential, user.id)
    if credential is None:
        raise HTTPException(status_code=401, detail="GitHub is not connected. Sign in again.")
    cipher = _cipher(request, settings)
    try:
        access_token = cipher.decrypt(credential.access_token_encrypted)
    except DecryptionError as exc:
        logger.error("GitHub credential decryption failed for user_id=%s", user.id)
        raise HTTPException(
            status_code=401, detail="GitHub connection needs to be renewed."
        ) from exc

    expires_at = credential.access_token_expires_at
    if expires_at is not None:
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC) + timedelta(minutes=2):
            if (
                not credential.refresh_token_encrypted
                or not settings.auth.client_id
                or not settings.auth.client_secret
            ):
                raise HTTPException(
                    status_code=401, detail="GitHub token expired. Reconnect GitHub."
                )
            try:
                refresh_token = cipher.decrypt(credential.refresh_token_encrypted)
                with httpx.Client(timeout=10.0, follow_redirects=False) as client:
                    response = client.post(
                        f"{settings.auth.oauth_url}/login/oauth/access_token",
                        data={
                            "client_id": settings.auth.client_id,
                            "client_secret": settings.auth.client_secret,
                            "grant_type": "refresh_token",
                            "refresh_token": refresh_token,
                        },
                        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
                    )
                payload = (
                    response.json()
                    if response.headers.get("content-type", "").startswith("application/json")
                    else {}
                )
                if (
                    response.is_error
                    or not isinstance(payload, dict)
                    or not payload.get("access_token")
                ):
                    raise ValueError("GitHub token refresh was rejected.")
                now = datetime.now(UTC)
                credential.access_token_encrypted = cipher.encrypt(str(payload["access_token"]))
                credential.access_token_expires_at = now + timedelta(
                    seconds=int(payload.get("expires_in", 28800))
                )
                if payload.get("refresh_token"):
                    credential.refresh_token_encrypted = cipher.encrypt(
                        str(payload["refresh_token"])
                    )
                    credential.refresh_token_expires_at = now + timedelta(
                        seconds=int(payload.get("refresh_token_expires_in", 15811200))
                    )
                if payload.get("scope") is not None:
                    credential.scopes = str(payload["scope"])[:500]
                session.commit()
                access_token = str(payload["access_token"])
            except (httpx.HTTPError, ValueError, KeyError, TypeError, DecryptionError) as exc:
                session.rollback()
                logger.warning(
                    "GitHub token refresh failed for user_id=%s (%s)", user.id, type(exc).__name__
                )
                raise HTTPException(
                    status_code=401, detail="GitHub token expired. Reconnect GitHub."
                ) from exc
    return access_token


def _github_request(
    request: Request,
    token: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: dict[str, Any] | None = None,
) -> Any:
    settings: Settings = auth_core.get_settings(request)
    url = f"{settings.github_api_url.rstrip('/')}/{path.lstrip('/')}"
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": API_VERSION,
        "User-Agent": USER_AGENT,
    }
    try:
        with httpx.Client(
            timeout=settings.github_timeout_seconds, follow_redirects=False
        ) as client:
            response = client.request(method, url, params=params, json=body, headers=headers)
    except httpx.TimeoutException as exc:
        raise HTTPException(status_code=504, detail="GitHub API request timed out.") from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail="Could not reach GitHub.") from exc

    if response.status_code == 204:
        return {"ok": True}
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if response.status_code == 401:
        raise HTTPException(
            status_code=401, detail="GitHub rejected the connection. Reconnect GitHub."
        )
    if response.status_code == 403:
        retry = response.headers.get("Retry-After")
        if retry:
            raise HTTPException(
                status_code=429, detail="GitHub rate limit reached.", headers={"Retry-After": retry}
            )
        raise HTTPException(
            status_code=403,
            detail="GitHub denied this action. Check repository access and App permissions.",
        )
    if response.status_code == 404:
        raise HTTPException(
            status_code=404, detail="GitHub repository or resource not found, or not accessible."
        )
    if response.status_code == 422:
        message = payload.get("message") if isinstance(payload, dict) else None
        raise HTTPException(
            status_code=422, detail=str(message or "GitHub rejected the request.")[:200]
        )
    if response.status_code >= 500:
        raise HTTPException(status_code=502, detail="GitHub is temporarily unavailable.")
    if response.is_error:
        raise HTTPException(status_code=response.status_code, detail="GitHub request failed.")
    return payload


def _identity(token: str, request: Request) -> dict[str, Any]:
    payload = _github_request(request, token, "GET", "/user")
    return {
        "login": payload.get("login"),
        "id": payload.get("id"),
        "avatar_url": payload.get("avatar_url"),
        "html_url": payload.get("html_url"),
        "scopes": [],
    }


@router.get("/account")
def connected_account(request: Request, user: CurrentUser, session: DbSession) -> dict[str, Any]:
    _access_token(request, user, session)
    credential = session.get(GitHubCredential, user.id)
    return {
        "connected": True,
        "login": user.github_login,
        "avatar_url": user.avatar_url,
        "scopes": [scope for scope in (credential.scopes or "").split() if scope],
        "token_expires_at": credential.access_token_expires_at.isoformat()
        if credential.access_token_expires_at
        else None,
        "permissions_model": "GitHub App permissions are enforced by GitHub per repository.",
    }


# GitHub App user-to-server tokens only see repositories where the App is installed;
# OAuth App tokens (``gho_``) see everything their scopes allow via ``/user/repos``.
GITHUB_APP_USER_TOKEN_PREFIX = "ghu_"
# Upper bound on repositories aggregated across installations for one listing.
MAX_INSTALLATION_REPOSITORIES = 1000
_SORT_KEYS = {
    "created": lambda item: item.get("created_at") or "",
    "updated": lambda item: item.get("updated_at") or "",
    "pushed": lambda item: item.get("pushed_at") or "",
    "full_name": lambda item: (item.get("full_name") or "").lower(),
}


def _repository_summary(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": item.get("id"),
        "full_name": item.get("full_name"),
        "name": item.get("name"),
        "owner": (item.get("owner") or {}).get("login"),
        "description": item.get("description"),
        "html_url": item.get("html_url"),
        "private": bool(item.get("private")),
        "default_branch": item.get("default_branch"),
        "language": item.get("language"),
        "stargazers_count": item.get("stargazers_count", 0),
        "open_issues_count": item.get("open_issues_count", 0),
        "updated_at": item.get("updated_at"),
        "permissions": item.get("permissions") or {},
        "topics": item.get("topics") or [],
    }


def _app_install_url(settings: Settings) -> str | None:
    slug = settings.auth.github_app_slug
    if not slug:
        return None
    return f"https://github.com/apps/{quote(slug, safe='')}/installations/new"


def _installation_repositories(
    request: Request, token: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (installations, repositories) visible to a GitHub App user token."""
    installations_payload = _github_request(
        request, token, "GET", "/user/installations", params={"per_page": 100}
    )
    installations = [
        item
        for item in (installations_payload or {}).get("installations") or []
        if isinstance(item, dict) and item.get("id") is not None
    ]
    repositories: dict[Any, dict[str, Any]] = {}
    for installation in installations:
        installation_id = int(installation["id"])
        page = 1
        while len(repositories) < MAX_INSTALLATION_REPOSITORIES:
            payload = _github_request(
                request,
                token,
                "GET",
                f"/user/installations/{installation_id}/repositories",
                params={"per_page": 100, "page": page},
            )
            batch = [
                item for item in (payload or {}).get("repositories") or [] if isinstance(item, dict)
            ]
            for item in batch:
                repositories.setdefault(item.get("id"), item)
            total = int((payload or {}).get("total_count") or 0)
            if len(batch) < 100 or page * 100 >= total:
                break
            page += 1
    return installations, list(repositories.values())


@router.get("/repositories")
def list_connected_repositories(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
    visibility: Annotated[str, Query(pattern="^(all|public|private)$")] = "all",
    affiliation: Annotated[
        str, Query(pattern="^(owner|collaborator|organization_member|all)$")
    ] = "all",
    sort: Annotated[str, Query(pattern="^(created|updated|pushed|full_name)$")] = "updated",
) -> dict[str, Any]:
    token = _access_token(request, user, session)
    if token.startswith(GITHUB_APP_USER_TOKEN_PREFIX):
        owner_login = None
        if affiliation == "owner":
            identity = _identity(token, request)
            owner_login = identity.get("login")
            if not isinstance(owner_login, str) or not owner_login:
                raise HTTPException(
                    status_code=502, detail="GitHub did not return the connected account."
                )
        return _list_app_installation_repositories(
            request,
            token,
            page=page,
            per_page=per_page,
            visibility=visibility,
            sort=sort,
            affiliation=affiliation,
            owner_login=owner_login,
        )
    repositories = _github_request(
        request,
        token,
        "GET",
        "/user/repos",
        params={
            "page": page,
            "per_page": per_page,
            "visibility": visibility,
            "affiliation": affiliation,
            "sort": sort,
            "direction": "desc",
        },
    )
    return {
        "items": [_repository_summary(item) for item in repositories if isinstance(item, dict)],
        "page": page,
        "per_page": per_page,
    }


def _list_app_installation_repositories(
    request: Request,
    token: str,
    *,
    page: int,
    per_page: int,
    visibility: str,
    sort: str,
    affiliation: str = "all",
    owner_login: str | None = None,
) -> dict[str, Any]:
    settings: Settings = auth_core.get_settings(request)
    installations, repositories = _installation_repositories(request, token)
    if not installations:
        return {
            "items": [],
            "page": page,
            "per_page": per_page,
            "total_count": 0,
            "reason": "app_not_installed",
            "install_url": _app_install_url(settings),
        }
    if visibility != "all":
        want_private = visibility == "private"
        repositories = [item for item in repositories if bool(item.get("private")) == want_private]
    # Installation scope can include organization/collaborator repositories. For
    # affiliation=owner, use GitHub's authenticated identity as the source of truth.
    if affiliation == "owner" and owner_login:
        repositories = [
            item
            for item in repositories
            if str((item.get("owner") or {}).get("login") or "").casefold()
            == owner_login.casefold()
        ]
    repositories.sort(key=_SORT_KEYS[sort], reverse=sort != "full_name")
    start = (page - 1) * per_page
    result: dict[str, Any] = {
        "items": [_repository_summary(item) for item in repositories[start : start + per_page]],
        "page": page,
        "per_page": per_page,
        "total_count": len(repositories),
    }
    if not repositories:
        # Installed, but no repository was granted to the App (e.g. "Only select
        # repositories" with none selected). Point at the installation settings.
        configure_url = next(
            (
                str(item["html_url"])
                for item in installations
                if str(item.get("html_url") or "").startswith("https://github.com/")
            ),
            None,
        )
        result["reason"] = "no_repositories_granted"
        result["install_url"] = configure_url or _app_install_url(settings)
    return result


def _repo_path(owner: str, repo: str) -> str:
    if not owner or not repo or any(ch in owner + repo for ch in "\\/?#"):
        raise HTTPException(status_code=422, detail="Invalid repository owner or name.")
    return f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"


@router.get("/repositories/{owner}/{repo}")
def get_repository(
    owner: str, repo: str, request: Request, user: CurrentUser, session: DbSession
) -> dict[str, Any]:
    token = _access_token(request, user, session)
    data = _github_request(request, token, "GET", _repo_path(owner, repo))
    return {
        "id": data.get("id"),
        "full_name": data.get("full_name"),
        "description": data.get("description"),
        "html_url": data.get("html_url"),
        "private": data.get("private"),
        "default_branch": data.get("default_branch"),
        "language": data.get("language"),
        "permissions": data.get("permissions") or {},
        "topics": data.get("topics") or [],
        "license": (data.get("license") or {}).get("spdx_id"),
        "archived": data.get("archived"),
        "fork": data.get("fork"),
    }


@router.get("/repositories/{owner}/{repo}/contents")
def get_repository_contents(
    owner: str,
    repo: str,
    request: Request,
    user: CurrentUser,
    session: DbSession,
    path: Annotated[str, Query(max_length=500)] = "",
    ref: Annotated[str | None, Query(max_length=200)] = None,
) -> Any:
    token = _access_token(request, user, session)
    params = {"ref": ref} if ref else None
    data = _github_request(
        request,
        token,
        "GET",
        _repo_path(owner, repo) + "/contents/" + quote(path.strip("/"), safe="/"),
        params=params,
    )
    if isinstance(data, dict):
        return {
            "type": data.get("type"),
            "name": data.get("name"),
            "path": data.get("path"),
            "sha": data.get("sha"),
            "size": data.get("size"),
            "html_url": data.get("html_url"),
            "download_url": data.get("download_url"),
            "content": data.get("content"),
            "encoding": data.get("encoding"),
        }
    return [
        {
            "type": item.get("type"),
            "name": item.get("name"),
            "path": item.get("path"),
            "sha": item.get("sha"),
            "size": item.get("size"),
            "html_url": item.get("html_url"),
        }
        for item in data
        if isinstance(item, dict)
    ]


@router.get("/repositories/{owner}/{repo}/issues")
def list_repository_issues(
    owner: str,
    repo: str,
    request: Request,
    user: CurrentUser,
    session: DbSession,
    state: Annotated[str, Query(pattern="^(open|closed|all)$")] = "open",
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
) -> Any:
    token = _access_token(request, user, session)
    data = _github_request(
        request,
        token,
        "GET",
        _repo_path(owner, repo) + "/issues",
        params={"state": state, "page": page, "per_page": per_page},
    )
    return {"items": data, "page": page, "per_page": per_page}


@router.get("/repositories/{owner}/{repo}/pulls")
def list_repository_pull_requests(
    owner: str,
    repo: str,
    request: Request,
    user: CurrentUser,
    session: DbSession,
    state: Annotated[str, Query(pattern="^(open|closed|all)$")] = "open",
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
) -> Any:
    token = _access_token(request, user, session)
    data = _github_request(
        request,
        token,
        "GET",
        _repo_path(owner, repo) + "/pulls",
        params={"state": state, "page": page, "per_page": per_page},
    )
    return {"items": data, "page": page, "per_page": per_page}


@router.get("/repositories/{owner}/{repo}/branches")
def list_repository_branches(
    owner: str,
    repo: str,
    request: Request,
    user: CurrentUser,
    session: DbSession,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
) -> Any:
    token = _access_token(request, user, session)
    data = _github_request(
        request,
        token,
        "GET",
        _repo_path(owner, repo) + "/branches",
        params={"page": page, "per_page": per_page},
    )
    return {"items": data, "page": page, "per_page": per_page}


@router.get("/repositories/{owner}/{repo}/commits")
def list_repository_commits(
    owner: str,
    repo: str,
    request: Request,
    user: CurrentUser,
    session: DbSession,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
    sha: Annotated[str | None, Query(max_length=200)] = None,
) -> Any:
    token = _access_token(request, user, session)
    params: dict[str, Any] = {"page": page, "per_page": per_page}
    if sha:
        params["sha"] = sha
    data = _github_request(
        request, token, "GET", _repo_path(owner, repo) + "/commits", params=params
    )
    return {"items": data, "page": page, "per_page": per_page}


@router.post("/repositories/{owner}/{repo}/issues", status_code=201)
def create_repository_issue(
    owner: str,
    repo: str,
    payload: dict[str, Any],
    request: Request,
    user: CurrentUser,
    session: DbSession,
) -> Any:
    auth_core.enforce_csrf(request, auth_core.get_settings(request))
    title = payload.get("title")
    body = payload.get("body", "")
    if not isinstance(title, str) or not title.strip() or len(title) > 256:
        raise HTTPException(status_code=422, detail="Issue title is required (max 256 characters).")
    if not isinstance(body, str) or len(body) > 65536:
        raise HTTPException(status_code=422, detail="Issue body must be at most 65,536 characters.")
    token = _access_token(request, user, session)
    repo_path = _repo_path(owner, repo)
    # Fail closed: the audit row is committed before the external write, so a write
    # can never happen without a durable record. Metadata only; never the body.
    audit = UserAuditEvent(
        user_id=user.id,
        action="github.issue.create",
        outcome="requested",
        target=repo_path[:300],
        details={"title_length": len(title.strip()), "body_length": len(body)},
    )
    session.add(audit)
    session.commit()
    try:
        result = _github_request(
            request,
            token,
            "POST",
            repo_path + "/issues",
            body={"title": title.strip(), "body": body},
        )
    except HTTPException as exc:
        audit.outcome = "failed"
        audit.details = {**audit.details, "status_code": exc.status_code}
        session.commit()
        raise
    audit.outcome = "succeeded"
    audit.details = {
        **audit.details,
        "issue_number": result.get("number"),
        "html_url": str(result.get("html_url") or "")[:300],
    }
    session.commit()
    logger.info(
        "audit action=github.issue.create user_id=%s target=%s issue=%s",
        user.id,
        repo_path,
        result.get("number"),
    )
    return {
        "number": result.get("number"),
        "title": result.get("title"),
        "html_url": result.get("html_url"),
        "state": result.get("state"),
    }


@router.get("/search/code")
def search_connected_code(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=200)],
    repository: Annotated[str | None, Query(max_length=150)] = None,
    page: Annotated[int, Query(ge=1, le=100)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
) -> dict[str, Any]:
    """Search code in repositories visible to this user; GitHub enforces private access."""
    query = q.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in query):
        raise HTTPException(status_code=422, detail="Search query contains invalid characters.")
    if repository:
        if not repository.count("/") == 1 or any(ch in repository for ch in "?#"):
            raise HTTPException(status_code=422, detail="Repository must be owner/name.")
        query = f"{query} repo:{repository}"
    token = _access_token(request, user, session)
    data = _github_request(
        request,
        token,
        "GET",
        "/search/code",
        params={"q": query, "page": page, "per_page": per_page},
    )
    return {
        "total_count": data.get("total_count", 0),
        "items": [
            {
                "name": item.get("name"),
                "path": item.get("path"),
                "sha": item.get("sha"),
                "html_url": item.get("html_url"),
                "repository": (item.get("repository") or {}).get("full_name"),
            }
            for item in data.get("items", [])
            if isinstance(item, dict)
        ],
        "page": page,
        "per_page": per_page,
    }


@router.get("/search/issues")
def search_connected_issues(
    request: Request,
    user: CurrentUser,
    session: DbSession,
    q: Annotated[str, Query(min_length=2, max_length=200)],
    page: Annotated[int, Query(ge=1, le=100)] = 1,
    per_page: Annotated[int, Query(ge=1, le=100)] = 30,
) -> dict[str, Any]:
    """Search issues and pull requests across repositories accessible to this user."""
    query = q.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in query):
        raise HTTPException(status_code=422, detail="Search query contains invalid characters.")
    token = _access_token(request, user, session)
    data = _github_request(
        request,
        token,
        "GET",
        "/search/issues",
        params={"q": query, "page": page, "per_page": per_page},
    )
    return {
        "total_count": data.get("total_count", 0),
        "items": data.get("items", []),
        "page": page,
        "per_page": per_page,
    }
