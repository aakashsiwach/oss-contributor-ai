import hmac
import json
import logging
from collections.abc import Iterator
from typing import Annotated
from urllib.parse import urlencode, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth as auth_core
from app.config import Settings
from app.crypto import DecryptionError, TokenCipher
from app.db import get_db_session
from app.github_oauth import (
    OAuthError,
    PendingLogin,
    authorize_url,
    exchange_code,
    fetch_identity,
    new_pending_login,
)
from app.github_permissions import has_public_repository_write_scope
from app.models import User
from app.schemas import AuthConfigResponse, ErrorResponse, SessionResponse, UserResponse
from app.user_store import store_credentials, upsert_user

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

AUTH_NOT_CONFIGURED_DETAIL = "GitHub sign-in is not configured on this server."
NO_STORE = {"Cache-Control": "no-store"}

DbSession = Annotated[Session, Depends(get_db_session)]
SettingsDep = Annotated[Settings, Depends(auth_core.get_settings)]


def get_oauth_http_client(request: Request) -> Iterator[httpx.Client]:
    settings = auth_core.get_settings(request)
    with httpx.Client(timeout=settings.github_timeout_seconds, follow_redirects=False) as client:
        yield client


OAuthHttp = Annotated[httpx.Client, Depends(get_oauth_http_client)]


def _require_configured(settings: Settings) -> None:
    if not settings.auth.configured:
        raise HTTPException(status_code=503, detail=AUTH_NOT_CONFIGURED_DETAIL)


def get_token_cipher(request: Request) -> TokenCipher:
    cipher = getattr(request.app.state, "token_cipher", None)
    if cipher is None:
        cipher = TokenCipher(auth_core.get_settings(request).auth.token_encryption_keys)
    return cipher


def _safe_return_to(value: str | None) -> str | None:
    """Allow only a same-origin relative MCP authorization continuation."""
    if not value or len(value) > 4096 or not value.startswith("/") or value.startswith("//"):
        return None
    if "\\" in value:
        return None
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or parsed.fragment or parsed.path != "/oauth/authorize":
        return None
    return urlunsplit(("", "", parsed.path, parsed.query, ""))


def _frontend_redirect(
    settings: Settings,
    error_code: str | None = None,
    return_to: str | None = None,
) -> RedirectResponse:
    base = (settings.auth.frontend_url or "").rstrip("/")
    safe_return = _safe_return_to(return_to)
    target = (
        f"{base}{safe_return}" if safe_return else (f"{base}/dashboard" if base else "/dashboard")
    )
    if error_code:
        target = f"{base}/?{urlencode({'auth_error': error_code})}"
    return RedirectResponse(target, status_code=status.HTTP_302_FOUND, headers=NO_STORE)


def _clear_oauth_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        auth_core.OAUTH_COOKIE,
        path=auth_core.OAUTH_COOKIE_PATH,
        secure=settings.auth.cookie_secure,
        httponly=True,
        samesite="lax",
    )


def _read_oauth_cookie(request: Request, cipher: TokenCipher) -> dict[str, object] | None:
    raw = request.cookies.get(auth_core.OAUTH_COOKIE)
    if not raw:
        return None
    try:
        data = json.loads(cipher.decrypt(raw, ttl_seconds=auth_core.OAUTH_STATE_TTL_SECONDS))
        return data if isinstance(data, dict) else None
    except (DecryptionError, ValueError, TypeError):
        return None


def _read_pending_login(request: Request, cipher: TokenCipher) -> PendingLogin | None:
    data = _read_oauth_cookie(request, cipher)
    if data is None or not data.get("s") or not data.get("v"):
        return None
    return PendingLogin(state=str(data["s"]), code_verifier=str(data["v"]))


def _read_pending_return_to(request: Request, cipher: TokenCipher) -> str | None:
    data = _read_oauth_cookie(request, cipher)
    value = data.get("r") if data else None
    return _safe_return_to(value if isinstance(value, str) else None)


@router.get("/config", response_model=AuthConfigResponse)
def auth_config(settings: SettingsDep) -> AuthConfigResponse:
    """Whether sign-in is available and whether saved opportunities require it."""
    return AuthConfigResponse(
        enabled=settings.auth.configured,
        required=settings.auth.auth_required,
    )


@router.get(
    "/github/login",
    status_code=302,
    responses={503: {"model": ErrorResponse, "description": "Sign-in not configured"}},
)
def github_login(
    settings: SettingsDep,
    cipher: Annotated[TokenCipher, Depends(get_token_cipher)],
    write_access: bool = False,
    return_to: str | None = None,
) -> RedirectResponse:
    """Start sign-in or request public-repository write permission explicitly."""
    _require_configured(settings)
    pending = new_pending_login()
    response = RedirectResponse(
        authorize_url(settings.auth, pending, write_access=write_access),
        status_code=status.HTTP_302_FOUND,
        headers=NO_STORE,
    )
    response.set_cookie(
        auth_core.OAUTH_COOKIE,
        cipher.encrypt(
            json.dumps(
                {
                    "s": pending.state,
                    "v": pending.code_verifier,
                    "r": _safe_return_to(return_to),
                }
            )
        ),
        max_age=auth_core.OAUTH_STATE_TTL_SECONDS,
        path=auth_core.OAUTH_COOKIE_PATH,
        secure=settings.auth.cookie_secure,
        httponly=True,
        # The callback is a top-level navigation from github.com, which Lax permits.
        samesite="lax",
    )
    return response


@router.get(
    "/github/callback",
    status_code=302,
    responses={503: {"model": ErrorResponse, "description": "Sign-in not configured"}},
)
def github_callback(
    request: Request,
    settings: SettingsDep,
    session: DbSession,
    http: OAuthHttp,
    cipher: Annotated[TokenCipher, Depends(get_token_cipher)],
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    """GitHub redirects here. Always answers with a redirect to the frontend."""
    _require_configured(settings)
    pending = _read_pending_login(request, cipher)
    return_to = _read_pending_return_to(request, cipher)

    def fail(error_code: str) -> RedirectResponse:
        response = _frontend_redirect(settings, error_code)
        _clear_oauth_cookie(response, settings)
        return response

    if pending is None:
        return fail("invalid_state")
    if error:
        return fail("access_denied" if error == "access_denied" else "authorization_failed")
    if not code or not state or not hmac.compare_digest(state, pending.state):
        return fail("invalid_state")

    try:
        tokens = exchange_code(http, settings.auth, code, pending)
        identity = fetch_identity(http, settings.github_api_url, tokens.access_token)
    except OAuthError as exc:
        return fail(exc.code)

    # Prevent session fixation: any session presented with the callback is discarded.
    auth_core.revoke_session(session, request.cookies.get(auth_core.SESSION_COOKIE))
    existing_user = session.scalars(
        select(User).where(User.github_user_id == identity.github_user_id)
    ).one_or_none()
    user = upsert_user(session, identity)
    if existing_user is None:
        user.access_status = "pending" if settings.auth.require_user_approval else "approved"
    is_bootstrap_admin = identity.github_user_id in settings.auth.admin_github_user_ids
    if is_bootstrap_admin:
        user.is_admin = True
        user.access_status = "approved"
    store_credentials(session, user, tokens, cipher)
    session_token = auth_core.create_session(session, user, settings.auth.session_ttl_seconds)
    session.commit()
    logger.info("User signed in: user_id=%s", user.id)

    response = _frontend_redirect(settings, return_to=return_to)
    auth_core.set_session_cookie(response, session_token, settings.auth)
    _clear_oauth_cookie(response, settings)
    return response


@router.get(
    "/me",
    response_model=UserResponse,
    responses={401: {"model": ErrorResponse, "description": "Not signed in"}},
)
def me(
    user: Annotated[User, Depends(auth_core.require_user)],
    response: Response,
    session: DbSession,
) -> UserResponse:
    response.headers["Cache-Control"] = "no-store"
    return _user_response(session, user)


def _user_response(session: Session, user: User) -> UserResponse:
    return UserResponse(
        id=user.id,
        github_login=user.github_login,
        avatar_url=user.avatar_url,
        access_status=user.access_status,
        is_admin=user.is_admin,
        github_write_authorized=has_public_repository_write_scope(session, user.id),
    )


@router.get("/session", response_model=SessionResponse)
def current_session(
    user: Annotated[User | None, Depends(auth_core.get_optional_user)],
    response: Response,
    session: DbSession,
) -> SessionResponse:
    """Like ``/me`` but returns 200 with ``user: null`` when signed out.

    The web app bootstraps from this endpoint so an anonymous visit does not produce a
    401 (which browsers always log as a console error).
    """
    response.headers["Cache-Control"] = "no-store"
    if user is None:
        return SessionResponse(authenticated=False, user=None)
    return SessionResponse(authenticated=True, user=_user_response(session, user))


@router.post(
    "/logout",
    status_code=204,
    response_class=Response,
    responses={403: {"model": ErrorResponse, "description": "CSRF check failed"}},
)
def logout(request: Request, settings: SettingsDep, session: DbSession) -> Response:
    """End the current session. Idempotent: succeeds when already signed out."""
    token = request.cookies.get(auth_core.SESSION_COOKIE)
    if token:
        auth_core.enforce_csrf(request, settings)
        auth_core.revoke_session(session, token)
    response = Response(status_code=204, headers=NO_STORE)
    auth_core.clear_session_cookie(response, settings.auth)
    return response
