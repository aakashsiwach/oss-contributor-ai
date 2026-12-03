"""Sessions, cookies, CSRF checks and request identity.

Session cookies carry an opaque random token. The database stores only its SHA-256,
so a database leak does not yield usable sessions.
"""

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.orm import Session

from app.config import AuthSettings, Settings, load_settings
from app.db import get_db_session
from app.models import User, UserSession

SESSION_COOKIE = "oca_session"
OAUTH_COOKIE = "oca_oauth"
OAUTH_COOKIE_PATH = "/api/v1/auth/github"
OAUTH_STATE_TTL_SECONDS = 600
CSRF_HEADER = "X-Requested-With"
CSRF_HEADER_VALUE = "oss-contributor-ai"
LAST_SEEN_RESOLUTION = timedelta(minutes=5)
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

AUTH_REQUIRED_DETAIL = "Authentication required."
CSRF_DETAIL = "Missing or invalid CSRF protection header."
ORIGIN_DETAIL = "Request origin is not allowed."


def get_settings(request: Request) -> Settings:
    settings = getattr(request.app.state, "settings", None)
    return settings if settings is not None else load_settings()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


# --- Session lifecycle ----------------------------------------------------------------


def create_session(session: Session, user: User, ttl_seconds: int) -> str:
    """Persist a new session and return the raw token for the cookie."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    session.add(
        UserSession(
            token_hash=hash_token(token),
            user_id=user.id,
            created_at=now,
            last_seen_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
    )
    return token


def resolve_session_user(session: Session, token: str | None) -> User | None:
    """Return the user for a valid, unexpired session token, else ``None``."""
    if not token or len(token) > 200:
        return None
    row = session.scalars(
        select(UserSession).where(UserSession.token_hash == hash_token(token))
    ).one_or_none()
    if row is None:
        return None
    now = datetime.now(UTC)
    if _aware(row.expires_at) <= now:
        session.delete(row)
        session.commit()
        return None
    if now - _aware(row.last_seen_at) > LAST_SEEN_RESOLUTION:
        row.last_seen_at = now
        session.commit()
    return session.get(User, row.user_id)


def revoke_session(session: Session, token: str | None) -> None:
    if token:
        session.execute(
            delete(UserSession)
            .where(UserSession.token_hash == hash_token(token))
            .execution_options(synchronize_session=False)
        )
        session.commit()


def purge_expired_sessions(session: Session) -> int:
    # synchronize_session=False: evaluating the WHERE clause in Python would compare
    # tz-naive values loaded from SQLite with an aware "now".
    result = session.execute(
        delete(UserSession)
        .where(UserSession.expires_at <= datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    session.expire_all()
    session.commit()
    return int(result.rowcount or 0)


# --- Cookies --------------------------------------------------------------------------


def set_session_cookie(response: Response, token: str, auth: AuthSettings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=auth.session_ttl_seconds,
        path="/",
        secure=auth.cookie_secure,
        httponly=True,
        samesite=auth.cookie_samesite,  # type: ignore[arg-type]
    )


def clear_session_cookie(response: Response, auth: AuthSettings) -> None:
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        secure=auth.cookie_secure,
        httponly=True,
        samesite=auth.cookie_samesite,  # type: ignore[arg-type]
    )


# --- CSRF -----------------------------------------------------------------------------


def enforce_csrf(request: Request, settings: Settings) -> None:
    """Protect cookie-authenticated state changes.

    A cross-site page cannot add a custom header without a CORS preflight, and the
    preflight only succeeds for allowlisted origins. When the browser sends
    ``Origin``, it must also be allowlisted.
    """
    if request.method not in UNSAFE_METHODS:
        return
    supplied = request.headers.get(CSRF_HEADER, "")
    if not hmac.compare_digest(supplied, CSRF_HEADER_VALUE):
        raise HTTPException(status_code=403, detail=CSRF_DETAIL)
    origin = request.headers.get("Origin")
    if origin is not None and origin not in _allowed_origins(settings):
        raise HTTPException(status_code=403, detail=ORIGIN_DETAIL)


def _allowed_origins(settings: Settings) -> set[str]:
    origins = set(settings.cors_origins)
    if settings.auth.frontend_url:
        origins.add(settings.auth.frontend_url)
    return origins


# --- Dependencies ---------------------------------------------------------------------


def get_optional_user(
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
) -> User | None:
    user = resolve_session_user(session, request.cookies.get(SESSION_COOKIE))
    if user is None:
        return None
    # Keep persisted admin flags aligned with the configured owner allowlist (by immutable id).
    should_be_admin = user.github_user_id in get_settings(request).auth.admin_github_user_ids
    if user.is_admin != should_be_admin:
        user.is_admin = should_be_admin
        session.commit()
    return user


def require_user(
    user: Annotated[User | None, Depends(get_optional_user)],
) -> User:
    if user is None:
        raise HTTPException(status_code=401, detail=AUTH_REQUIRED_DETAIL)
    return user


@dataclass(frozen=True)
class OpportunityOwner:
    """Whose saved opportunities a request operates on. ``None`` is the shared list."""

    user_id: uuid.UUID | None


def get_opportunity_owner(
    request: Request,
    session: Annotated[Session, Depends(get_db_session)],
) -> OpportunityOwner:
    """With AUTH_REQUIRED, the caller's own records; otherwise the legacy shared list."""
    settings = get_settings(request)
    if not settings.auth.auth_required:
        return OpportunityOwner(user_id=None)
    user = resolve_session_user(session, request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(status_code=401, detail=AUTH_REQUIRED_DETAIL)
    enforce_csrf(request, settings)
    return OpportunityOwner(user_id=user.id)


def owned_by(model: Any, owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    """Scope a user-owned ORM query to ``owner_id`` or legacy shared (NULL) rows."""
    if owner_id is None:
        return model.user_id.is_(None)
    return model.user_id == owner_id


def auth_common_responses(error_model: type[Any]) -> dict[int | str, dict[str, Any]]:
    """Shared OpenAPI error response descriptors for owner-scoped endpoints."""
    return {
        401: {"model": error_model, "description": "Sign-in required (AUTH_REQUIRED=true)"},
        403: {"model": error_model, "description": "CSRF check failed (AUTH_REQUIRED=true)"},
        503: {"model": error_model, "description": "Database not configured or unavailable"},
    }
