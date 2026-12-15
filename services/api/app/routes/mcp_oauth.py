"""OAuth 2.1 authorization-code + PKCE bridge for ChatGPT and remote MCP clients.

The authorization server issues the same opaque, hashed MCP access tokens used by
Cursor/Claude. The MCP resource server remains owner-scoped and validates every
request through MCPBearerAuthMiddleware.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app import auth as auth_core
from app.crypto import DecryptionError, TokenCipher
from app.db import get_db_session
from app.models import MCPAccessToken, MCPAuthorizationCode, MCPOAuthClient, User

router = APIRouter(tags=["mcp-oauth"])
DbSession = Annotated[Session, Depends(get_db_session)]

MCP_SCOPES = (
    "tasks:read",
    "tasks:write",
    "repository:read",
    "ci:read",
    "workflow:run",
    "workflow:control",
    "tasks:approve",
    "github:write",
    "executor:write",
)
DEFAULT_SCOPES = ("tasks:read", "repository:read", "ci:read")
AUTHORIZATION_CODE_TTL_SECONDS = 300
ACCESS_TOKEN_TTL_SECONDS = 60 * 60
REFRESH_TOKEN_TTL_SECONDS = 30 * 24 * 60 * 60
CONSENT_TTL_SECONDS = 600
CODE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")


def _issuer(request: Request) -> str:
    settings = auth_core.get_settings(request)
    # Both MCP discovery and the OAuth challenge must advertise the same trusted public origin.
    public_url = os.getenv("MCP_PUBLIC_URL") or settings.auth.frontend_url
    if public_url:
        return public_url.rstrip("/")
    return str(request.base_url).rstrip("/")


def _resource_url(request: Request) -> str:
    return f"{_issuer(request)}/mcp/"


def _token_cipher(request: Request) -> TokenCipher:
    cipher = getattr(request.app.state, "token_cipher", None)
    if cipher is not None:
        return cipher
    settings = auth_core.get_settings(request)
    return TokenCipher(settings.auth.token_encryption_keys)


def _oauth_error(error: str, description: str, *, status_code: int = 400) -> JSONResponse:
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status_code,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


def _first(values: dict[str, list[str]], key: str, default: str = "") -> str:
    entries = values.get(key) or []
    return entries[0] if entries else default


def _parse_form(request: Request, body: bytes) -> dict[str, list[str]]:
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/x-www-form-urlencoded":
        raise HTTPException(status_code=415, detail="Expected application/x-www-form-urlencoded.")
    try:
        return parse_qs(body.decode("utf-8"), keep_blank_values=True, strict_parsing=False)
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid form encoding.") from exc


def _valid_redirect_uri(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        if not parsed.scheme or not parsed.netloc or parsed.fragment:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.scheme == "https":
            return True
        return parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def _append_query(url: str, values: dict[str, str]) -> str:
    parsed = urlsplit(url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    query.extend(values.items())
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _validate_authorization_request(
    request: Request, session: Session
) -> tuple[MCPOAuthClient, dict[str, Any]]:
    query = request.query_params
    client_id = query.get("client_id", "")
    client = session.get(MCPOAuthClient, client_id) if client_id else None
    if client is None:
        raise HTTPException(status_code=400, detail="Unknown OAuth client_id.")
    redirect_uri = query.get("redirect_uri", "")
    if redirect_uri not in (client.redirect_uris or []):
        raise HTTPException(
            status_code=400, detail="redirect_uri is not registered for this client."
        )
    if query.get("response_type") != "code":
        raise HTTPException(status_code=400, detail="Only response_type=code is supported.")
    state = query.get("state", "")
    challenge = query.get("code_challenge", "")
    if not state or len(state) > 512:
        raise HTTPException(status_code=400, detail="A valid OAuth state parameter is required.")
    if query.get("code_challenge_method") != "S256" or not re.fullmatch(
        r"[A-Za-z0-9_-]{43}", challenge
    ):
        raise HTTPException(
            status_code=400, detail="PKCE with code_challenge_method=S256 is required."
        )

    requested_resource = query.get("resource") or _resource_url(request)
    accepted_resources = {_resource_url(request), _resource_url(request).rstrip("/")}
    if requested_resource not in accepted_resources:
        raise HTTPException(
            status_code=400, detail="The requested resource is not this MCP server."
        )

    raw_scope = query.get("scope", " ".join(DEFAULT_SCOPES))
    scopes = list(dict.fromkeys(raw_scope.split()))
    if not scopes or any(scope not in MCP_SCOPES for scope in scopes):
        raise HTTPException(status_code=400, detail="The requested OAuth scope is not supported.")

    return client, {
        "client_id": client.client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "scopes": scopes,
        "resource": requested_resource,
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource_metadata(request: Request) -> JSONResponse:
    """RFC 9728 discovery document for the MCP resource."""
    return JSONResponse(
        {
            "resource": _resource_url(request),
            "authorization_servers": [_issuer(request)],
            "scopes_supported": list(MCP_SCOPES),
            "bearer_methods_supported": ["header"],
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.get("/.well-known/oauth-authorization-server")
def authorization_server_metadata(request: Request) -> JSONResponse:
    """RFC 8414 metadata; ChatGPT uses DCR and authorization-code + PKCE."""
    issuer = _issuer(request)
    return JSONResponse(
        {
            "issuer": issuer,
            "authorization_endpoint": f"{issuer}/oauth/authorize",
            "token_endpoint": f"{issuer}/oauth/token",
            "registration_endpoint": f"{issuer}/oauth/register",
            "response_types_supported": ["code"],
            "response_modes_supported": ["query"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": list(MCP_SCOPES),
            "authorization_response_iss_parameter_supported": True,
            "resource_parameter_supported": True,
        },
        headers={"Cache-Control": "public, max-age=300"},
    )


@router.post("/oauth/register")
async def register_oauth_client(request: Request, session: DbSession) -> JSONResponse:
    """RFC 7591 dynamic client registration for public OAuth clients."""
    try:
        payload = await request.json()
    except ValueError:
        return _oauth_error("invalid_client_metadata", "A JSON registration body is required.")
    if not isinstance(payload, dict):
        return _oauth_error("invalid_client_metadata", "Client metadata must be a JSON object.")

    redirect_uris = payload.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list)
        or not 1 <= len(redirect_uris) <= 10
        or any(
            not isinstance(uri, str) or len(uri) > 2048 or not _valid_redirect_uri(uri)
            for uri in redirect_uris
        )
        or len(set(redirect_uris)) != len(redirect_uris)
    ):
        return _oauth_error(
            "invalid_redirect_uri",
            "Register one to ten unique HTTPS redirect URIs (localhost HTTP is allowed for native clients).",
        )

    grant_types = payload.get("grant_types", ["authorization_code"])
    response_types = payload.get("response_types", ["code"])
    auth_method = payload.get("token_endpoint_auth_method", "none")
    if (
        not isinstance(grant_types, list)
        or "authorization_code" not in grant_types
        or any(item not in {"authorization_code", "refresh_token"} for item in grant_types)
        or response_types != ["code"]
        or auth_method != "none"
    ):
        return _oauth_error(
            "invalid_client_metadata",
            "Only public authorization-code clients (with optional refresh tokens) and token_endpoint_auth_method=none are supported.",
        )

    client_name = payload.get("client_name") or "MCP client"
    if not isinstance(client_name, str) or not client_name.strip() or len(client_name) > 100:
        return _oauth_error(
            "invalid_client_metadata", "client_name must be between 1 and 100 characters."
        )

    client_id = "ossai_client_" + secrets.token_urlsafe(24)
    now = datetime.now(UTC)
    session.add(
        MCPOAuthClient(
            client_id=client_id,
            client_name=client_name.strip(),
            redirect_uris=redirect_uris,
            grant_types=grant_types,
            response_types=response_types,
            created_at=now,
        )
    )
    session.commit()
    return JSONResponse(
        {
            "client_id": client_id,
            "client_id_issued_at": int(time.time()),
            "client_name": client_name.strip(),
            "redirect_uris": redirect_uris,
            "grant_types": grant_types,
            "response_types": response_types,
            "token_endpoint_auth_method": "none",
        },
        status_code=201,
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


@router.get("/oauth/authorize")
def authorize(
    request: Request,
    session: DbSession,
) -> Response:
    """Validate the authorization request and ask the signed-in user for consent."""
    settings = auth_core.get_settings(request)
    if not settings.auth.configured or not settings.auth.frontend_url:
        raise HTTPException(status_code=503, detail="GitHub sign-in is not configured.")

    client, parameters = _validate_authorization_request(request, session)
    user = auth_core.resolve_session_user(session, request.cookies.get(auth_core.SESSION_COOKIE))
    if user is None:
        return_to = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        login_query = urlencode({"return_to": return_to})
        return RedirectResponse(
            f"{_issuer(request)}/api/v1/auth/github/login?{login_query}",
            status_code=303,
            headers={"Cache-Control": "no-store"},
        )
    if user.access_status != "approved":
        raise HTTPException(status_code=403, detail="Workspace access has not been approved.")

    consent_payload = {**parameters, "user_id": str(user.id)}
    consent_token = _token_cipher(request).encrypt(
        json.dumps(consent_payload, separators=(",", ":"))
    )
    scope_labels = {
        "tasks:read": "Read your tasks and pipeline status",
        "tasks:write": "Save a contribution task from an open issue after repository inspection",
        "repository:read": "Read pinned repository context and approved source files",
        "ci:read": "Read tracked CI runs and redacted job logs",
        "workflow:run": "Start explicitly requested contribution pipelines",
        "workflow:control": "Retry, pause and resume your pipelines",
        "tasks:approve": "Approve a validated task patch by its SHA-256 digest",
        "github:write": "Submit an approved task patch as a draft pull request",
        "executor:write": "Claim and submit a scoped coding-executor patch after an OSS implementation failure",
    }
    requested = "".join(
        f"<li>{html.escape(scope_labels[scope])}</li>" for scope in parameters["scopes"]
    )
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Authorize {html.escape(client.client_name)}</title>
<style>
body{{font:16px system-ui,sans-serif;background:#f5f7fa;color:#172033;margin:0;padding:32px}}
main{{max-width:560px;margin:8vh auto;background:white;border:1px solid #dce2ea;border-radius:16px;padding:28px;box-shadow:0 12px 40px #17203312}}
h1{{font-size:24px;margin-top:0}}li{{margin:10px 0}}button{{border:0;border-radius:9px;padding:12px 18px;font-weight:600;cursor:pointer}}
.allow{{background:#155eef;color:#fff}}.deny{{background:#eef1f5;color:#172033;margin-left:8px}}
small{{color:#58657a}}
</style></head><body><main>
<p><small>OSS CONTRIBUTOR AI · MCP ACCESS</small></p>
<h1>Allow {html.escape(client.client_name)} to connect?</h1>
<p>This client is requesting access to your OSS Contributor AI workspace.</p>
<ul>{requested}</ul>
<p><small>You can revoke access at any time from AI Agents &amp; Models. Workflow actions remain subject to your existing approval and GitHub permissions.</small></p>
<form method="post" action="/oauth/authorize">
<input type="hidden" name="consent_token" value="{html.escape(consent_token, quote=True)}">
<button class="allow" type="submit" name="decision" value="approve">Allow access</button>
<button class="deny" type="submit" name="decision" value="deny">Deny</button>
</form></main></body></html>"""
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@router.post("/oauth/authorize")
async def complete_authorization(
    request: Request,
    session: DbSession,
) -> Response:
    """Consume the signed consent form and issue a short-lived, single-use code."""
    settings = auth_core.get_settings(request)
    if not settings.auth.configured:
        return _oauth_error("server_error", "GitHub sign-in is not configured.", status_code=503)
    try:
        form = _parse_form(request, await request.body())
    except HTTPException as exc:
        return _oauth_error("invalid_request", str(exc.detail), status_code=exc.status_code)
    consent_token = _first(form, "consent_token")
    try:
        payload = json.loads(
            _token_cipher(request).decrypt(consent_token, ttl_seconds=CONSENT_TTL_SECONDS)
        )
    except (DecryptionError, ValueError, TypeError):
        return _oauth_error("invalid_request", "The consent form expired. Restart authorization.")
    user = auth_core.resolve_session_user(session, request.cookies.get(auth_core.SESSION_COOKIE))
    if user is None or user.access_status != "approved" or str(user.id) != payload.get("user_id"):
        return _oauth_error(
            "access_denied", "Sign in again before granting MCP access.", status_code=401
        )

    redirect_uri = payload.get("redirect_uri")
    state = payload.get("state")
    if not isinstance(redirect_uri, str) or not isinstance(state, str):
        return _oauth_error("invalid_request", "The consent request is invalid.")

    origin = request.headers.get("origin")
    if origin:
        expected_origin = _issuer(request)
        if origin.rstrip("/") != expected_origin:
            return _oauth_error(
                "invalid_request", "The consent form origin is not trusted.", status_code=403
            )

    if _first(form, "decision") != "approve":
        return RedirectResponse(
            _append_query(
                redirect_uri, {"error": "access_denied", "state": state, "iss": _issuer(request)}
            ),
            status_code=303,
            headers={"Cache-Control": "no-store"},
        )

    client_id = payload.get("client_id")
    client = session.get(MCPOAuthClient, client_id) if isinstance(client_id, str) else None
    if client is None or redirect_uri not in (client.redirect_uris or []):
        return _oauth_error("invalid_request", "The OAuth client registration is no longer valid.")
    now = datetime.now(UTC)
    code = secrets.token_urlsafe(40)
    session.add(
        MCPAuthorizationCode(
            id=secrets.token_hex(16),
            code_hash=hashlib.sha256(code.encode("utf-8")).hexdigest(),
            client_id=client.client_id,
            user_id=user.id,
            redirect_uri=redirect_uri,
            code_challenge=payload["code_challenge"],
            scopes=payload["scopes"],
            resource=payload["resource"],
            created_at=now,
            expires_at=now + timedelta(seconds=AUTHORIZATION_CODE_TTL_SECONDS),
            used_at=None,
        )
    )
    session.commit()
    return RedirectResponse(
        _append_query(
            redirect_uri,
            {"code": code, "state": state, "iss": _issuer(request)},
        ),
        status_code=303,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/oauth/token")
async def exchange_authorization_code(
    request: Request,
    session: DbSession,
) -> JSONResponse:
    """Exchange a one-use authorization code and S256 verifier for a scoped MCP token."""
    try:
        form = _parse_form(request, await request.body())
    except HTTPException as exc:
        return _oauth_error("invalid_request", str(exc.detail), status_code=exc.status_code)

    grant_type = _first(form, "grant_type")
    client_id = _first(form, "client_id")
    if grant_type == "refresh_token":
        refresh_value = _first(form, "refresh_token")
        if not client_id or not refresh_value:
            return _oauth_error("invalid_request", "client_id and refresh_token are required.")
        client = session.get(MCPOAuthClient, client_id)
        if client is None:
            return _oauth_error("invalid_client", "The OAuth client is not registered.")
        if "refresh_token" not in (client.grant_types or []):
            return _oauth_error(
                "unauthorized_client", "This OAuth client is not authorized for refresh_token."
            )
        refresh_hash = hashlib.sha256(refresh_value.encode("utf-8")).hexdigest()
        existing = session.scalars(
            select(MCPAccessToken).where(
                MCPAccessToken.oauth_client_id == client_id,
                MCPAccessToken.refresh_token_hash == refresh_hash,
                MCPAccessToken.revoked_at.is_(None),
            )
        ).one_or_none()
        now = datetime.now(UTC)
        if (
            existing is None
            or existing.refresh_expires_at is None
            or (
                existing.refresh_expires_at.replace(tzinfo=UTC)
                if existing.refresh_expires_at.tzinfo is None
                else existing.refresh_expires_at
            )
            <= now
        ):
            return _oauth_error(
                "invalid_grant", "The refresh token is invalid, expired or revoked."
            )
        user = session.get(User, existing.user_id)
        if user is None or user.access_status != "approved":
            return _oauth_error("access_denied", "Workspace access is no longer approved.")
        access_token = "ossmcp_" + secrets.token_urlsafe(32)
        next_refresh = "ossmcp_rt_" + secrets.token_urlsafe(40)
        existing.token_hash = auth_core.hash_token(access_token)
        # Keep the original audience bound to the refreshed access token.
        existing.refresh_token_hash = auth_core.hash_token(next_refresh)
        existing.expires_at = now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS)
        existing.refresh_expires_at = now + timedelta(seconds=REFRESH_TOKEN_TTL_SECONDS)
        existing.last_used_at = None
        session.commit()
        return JSONResponse(
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": ACCESS_TOKEN_TTL_SECONDS,
                "refresh_token": next_refresh,
                "scope": " ".join(existing.scopes or []),
            },
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )
    if grant_type != "authorization_code":
        return _oauth_error(
            "unsupported_grant_type", "Only authorization_code and refresh_token are supported."
        )
    code_value = _first(form, "code")
    redirect_uri = _first(form, "redirect_uri")
    verifier = _first(form, "code_verifier")
    if not all((client_id, code_value, redirect_uri, verifier)):
        return _oauth_error(
            "invalid_request", "client_id, code, redirect_uri and code_verifier are required."
        )

    client = session.get(MCPOAuthClient, client_id)
    if client is None or redirect_uri not in (client.redirect_uris or []):
        return _oauth_error("invalid_grant", "The OAuth client or redirect URI is invalid.")
    if not CODE_VERIFIER_RE.fullmatch(verifier):
        return _oauth_error("invalid_grant", "The PKCE code_verifier is invalid.")

    code_hash = hashlib.sha256(code_value.encode("utf-8")).hexdigest()
    authorization = session.scalars(
        select(MCPAuthorizationCode).where(MCPAuthorizationCode.code_hash == code_hash)
    ).one_or_none()
    now = datetime.now(UTC)
    if (
        authorization is None
        or authorization.client_id != client_id
        or authorization.redirect_uri != redirect_uri
        or authorization.used_at is not None
        or (
            authorization.expires_at.replace(tzinfo=UTC)
            if authorization.expires_at.tzinfo is None
            else authorization.expires_at
        )
        <= now
    ):
        return _oauth_error(
            "invalid_grant", "The authorization code is invalid, expired or already used."
        )

    resource = _first(form, "resource", authorization.resource)
    if resource != authorization.resource:
        return _oauth_error(
            "invalid_target", "The authorization code was issued for a different resource."
        )
    if not secrets.compare_digest(_pkce_challenge(verifier), authorization.code_challenge):
        return _oauth_error("invalid_grant", "PKCE verification failed.")

    requested_scope = _first(form, "scope")
    scopes = list(authorization.scopes or [])
    if requested_scope:
        requested = list(dict.fromkeys(requested_scope.split()))
        if not requested or any(scope not in scopes for scope in requested):
            return _oauth_error("invalid_scope", "The requested scope exceeds the user's consent.")
        scopes = requested

    user = session.get(User, authorization.user_id)
    if user is None or user.access_status != "approved":
        return _oauth_error("access_denied", "Workspace access is no longer approved.")

    # Atomically consume the code so concurrent exchanges cannot mint two tokens.
    consumed = session.execute(
        update(MCPAuthorizationCode)
        .where(
            MCPAuthorizationCode.id == authorization.id,
            MCPAuthorizationCode.used_at.is_(None),
            MCPAuthorizationCode.expires_at > now,
        )
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    if consumed.rowcount != 1:
        session.rollback()
        return _oauth_error("invalid_grant", "The authorization code was already used.")

    if "authorization_code" not in (client.grant_types or []):
        return _oauth_error(
            "unauthorized_client", "This OAuth client is not authorized for authorization_code."
        )
    active_count = session.scalar(
        select(func.count())
        .select_from(MCPAccessToken)
        .where(
            MCPAccessToken.user_id == user.id,
            MCPAccessToken.revoked_at.is_(None),
            MCPAccessToken.expires_at > now,
        )
    )
    if int(active_count or 0) >= 10:
        session.rollback()
        return _oauth_error(
            "access_denied",
            "Revoke an existing MCP token before connecting another client.",
            status_code=403,
        )

    access_token = "ossmcp_" + secrets.token_urlsafe(32)
    refresh_allowed = "refresh_token" in (client.grant_types or [])
    refresh_token = "ossmcp_rt_" + secrets.token_urlsafe(40) if refresh_allowed else None
    session.add(
        MCPAccessToken(
            user_id=user.id,
            token_hash=auth_core.hash_token(access_token),
            name=f"{client.client_name[:65]} (OAuth)",
            scopes=scopes,
            oauth_client_id=client.client_id,
            resource=authorization.resource,
            refresh_token_hash=auth_core.hash_token(refresh_token) if refresh_token else None,
            refresh_expires_at=(
                now + timedelta(seconds=REFRESH_TOKEN_TTL_SECONDS) if refresh_token else None
            ),
            created_at=now,
            expires_at=now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS),
            last_used_at=None,
            revoked_at=None,
        )
    )
    session.commit()
    return JSONResponse(
        {
            "access_token": access_token,
            "token_type": "Bearer",
            "expires_in": ACCESS_TOKEN_TTL_SECONDS,
            **({"refresh_token": refresh_token} if refresh_token else {}),
            "scope": " ".join(scopes),
        },
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )
