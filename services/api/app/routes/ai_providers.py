"""Authenticated per-user AI provider connection management."""
import ipaddress
import socket
from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_provider_store import UserAIProvider
from app.auth import enforce_csrf, get_settings, require_user
from app.crypto import DecryptionError
from app.db import get_db_session
from app.models import User

router = APIRouter(prefix="/api/v1/ai/providers", tags=["ai-providers"])
DbSession = Annotated[Session, Depends(get_db_session)]
CurrentUser = Annotated[User, Depends(require_user)]
ProviderName = Literal["openrouter", "ollama"]


class ProviderUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    provider: ProviderName
    api_key: str | None = Field(default=None, min_length=8, max_length=4096)
    base_url: str | None = Field(default=None, max_length=500)
    selected_model: str = Field(min_length=1, max_length=200)
    priority: int = Field(default=100, ge=0, le=1000)
    enabled: bool = True

    @field_validator("selected_model")
    @classmethod
    def validate_model(cls, value: str) -> str:
        if any(ord(c) < 32 for c in value):
            raise ValueError("Model identifier contains invalid characters.")
        return value


class ProviderStatus(BaseModel):
    provider: ProviderName
    configured: bool
    enabled: bool
    selected_model: str
    priority: int
    key_hint: str | None = None
    last_validation_status: str
    last_validated_at: datetime | None = None
    base_url: str | None = None


class ProviderList(BaseModel):
    items: list[ProviderStatus]


def _validate_base_url(provider: str, raw: str | None) -> str | None:
    if provider == "openrouter":
        if raw:
            raise HTTPException(422, "OpenRouter uses its fixed API endpoint; base_url is not configurable.")
        return None
    if not raw:
        raise HTTPException(422, "Ollama requires a reachable base_url.")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise HTTPException(422, "Cloud-hosted Ollama connections must use HTTPS.")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise HTTPException(422, "Ollama URL is invalid.")
    # Reject literal private, loopback, link-local, multicast and reserved addresses.
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address and not address.is_global:
        raise HTTPException(422, "Ollama URL resolves to a prohibited IP address.")
    if address is None:
        try:
            resolved = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
            if not resolved or any(not ipaddress.ip_address(item[4][0]).is_global for item in resolved):
                raise HTTPException(422, "Ollama hostname resolves to a prohibited IP address.")
        except OSError as exc:
            raise HTTPException(422, "Ollama hostname could not be safely resolved.") from exc
    return raw.rstrip("/")


def _safe_status(row: UserAIProvider) -> ProviderStatus:
    return ProviderStatus(
        provider=row.provider,
        configured=bool(row.encrypted_api_key) if row.provider == "openrouter" else bool(row.base_url),
        enabled=row.enabled,
        selected_model=row.selected_model,
        priority=row.priority,
        key_hint=row.key_hint,
        last_validation_status=row.last_validation_status,
        last_validated_at=row.last_validated_at,
        base_url=row.base_url,
    )


@router.get("", response_model=ProviderList)
def list_providers(session: DbSession, user: CurrentUser) -> ProviderList:
    if user.access_status != "approved":
        raise HTTPException(403, "Workspace access is not approved.")
    rows = session.scalars(
        select(UserAIProvider).where(UserAIProvider.user_id == user.id).order_by(UserAIProvider.priority, UserAIProvider.provider)
    ).all()
    return ProviderList(items=[_safe_status(row) for row in rows])


@router.put("/{provider}", response_model=ProviderStatus)
def save_provider(
    provider: ProviderName,
    payload: ProviderUpsert,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> ProviderStatus:
    enforce_csrf(request, get_settings(request))
    if user.access_status != "approved":
        raise HTTPException(403, "Workspace access is not approved.")
    if payload.provider != provider:
        raise HTTPException(422, "Provider path and request body must match.")
    base_url = _validate_base_url(provider, payload.base_url)
    row = session.scalar(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user.id, UserAIProvider.provider == provider
        )
    )
    if provider == "openrouter" and not payload.api_key and (row is None or not row.encrypted_api_key):
        raise HTTPException(422, "An OpenRouter API key is required.")
    if row is None:
        row = UserAIProvider(
            user_id=user.id,
            provider=provider,
            selected_model=payload.selected_model,
        )
        session.add(row)
    if payload.api_key:
        cipher = getattr(request.app.state, "token_cipher", None)
        if cipher is None:
            raise HTTPException(503, "Secret encryption is not configured on this server.")
        row.encrypted_api_key = cipher.encrypt(payload.api_key)
        row.key_hint = payload.api_key[-4:]
    row.base_url = base_url
    row.selected_model = payload.selected_model
    row.priority = payload.priority
    row.enabled = payload.enabled
    row.last_validation_status = "not_tested"
    session.commit()
    session.refresh(row)
    return _safe_status(row)


@router.post("/{provider}/validate", response_model=ProviderStatus)
async def validate_provider(
    provider: ProviderName,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> ProviderStatus:
    enforce_csrf(request, get_settings(request))
    if user.access_status != "approved":
        raise HTTPException(403, "Workspace access is not approved.")
    row = session.scalar(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user.id, UserAIProvider.provider == provider
        )
    )
    if user.access_status != "approved":
        raise HTTPException(403, "Workspace access is not approved.")
    if row is None or not row.enabled:
        raise HTTPException(404, "Enabled provider configuration was not found.")
    try:
        timeout = httpx.Timeout(8.0, connect=3.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            if provider == "openrouter":
                cipher = getattr(request.app.state, "token_cipher", None)
                if cipher is None or not row.encrypted_api_key:
                    raise HTTPException(503, "Provider secret cannot be decrypted on this server.")
                try:
                    key = cipher.decrypt(row.encrypted_api_key)
                except DecryptionError as exc:
                    raise HTTPException(503, "Stored provider credential could not be decrypted.") from exc
                response = await client.get(
                    "https://openrouter.ai/api/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                )
            else:
                # Re-resolve immediately before use. This catches DNS changes since save;
                # production egress firewalling is still required to close DNS TOCTOU.
                safe_url = _validate_base_url("ollama", row.base_url)
                response = await client.get(f"{safe_url}/api/tags")
            response.raise_for_status()
            provider_payload = response.json()
            if provider == "openrouter":
                available_models = {
                    str(item.get("id", ""))
                    for item in provider_payload.get("data", [])
                    if isinstance(item, dict)
                }
            else:
                available_models = {
                    str(item.get("name", ""))
                    for item in provider_payload.get("models", [])
                    if isinstance(item, dict)
                }
            if row.selected_model not in available_models:
                row.last_validation_status = "invalid_model"
                row.last_validated_at = datetime.now(UTC)
                session.commit()
                raise HTTPException(
                    422,
                    "Selected model is not present in the connected provider's current model catalog.",
                )
        row.last_validation_status = "valid"
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError):
        row.last_validation_status = "failed"
        row.last_validated_at = datetime.now(UTC)
        session.commit()
        raise HTTPException(502, "Provider validation failed. Check the endpoint, credentials and availability.")
    row.last_validated_at = datetime.now(UTC)
    session.commit()
    session.refresh(row)
    return _safe_status(row)


@router.delete("/{provider}", status_code=204)
def delete_provider(
    provider: ProviderName,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> None:
    enforce_csrf(request, get_settings(request))
    row = session.scalar(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user.id, UserAIProvider.provider == provider
        )
    )
    if user.access_status != "approved":
        raise HTTPException(403, "Workspace access is not approved.")
    if row is not None:
        session.delete(row)
        session.commit()


class ModelCatalogItem(BaseModel):
    id: str
    name: str
    free: bool | None = None
    context_length: int | None = None


class ModelCatalogResponse(BaseModel):
    provider: ProviderName
    retrieved_at: datetime
    items: list[ModelCatalogItem]


@router.get("/{provider}/models", response_model=ModelCatalogResponse)
async def list_provider_models(
    provider: ProviderName,
    request: Request,
    session: DbSession,
    user: CurrentUser,
) -> ModelCatalogResponse:
    """Fetch a bounded, provider-sourced model catalog for the current user."""
    if user.access_status != "approved":
        raise HTTPException(403, "Workspace access is not approved.")
    row = session.scalar(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user.id,
            UserAIProvider.provider == provider,
            UserAIProvider.enabled.is_(True),
        )
    )
    if row is None:
        raise HTTPException(404, "Enabled provider configuration was not found.")
    timeout = httpx.Timeout(8.0, connect=3.0)
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            if provider == "openrouter":
                cipher = getattr(request.app.state, "token_cipher", None)
                if cipher is None or not row.encrypted_api_key:
                    raise HTTPException(503, "Provider secret cannot be decrypted on this server.")
                try:
                    key = cipher.decrypt(row.encrypted_api_key)
                except DecryptionError as exc:
                    raise HTTPException(503, "Stored provider credential could not be decrypted.") from exc
                response = await client.get(
                    "https://openrouter.ai/api/v1/models",
                    headers={"Authorization": f"Bearer {key}"},
                )
            else:
                safe_url = _validate_base_url("ollama", row.base_url)
                response = await client.get(f"{safe_url}/api/tags")
            response.raise_for_status()
            if len(response.content) > 2_000_000:
                raise HTTPException(502, "Provider model catalog exceeded the response size limit.")
            payload = response.json()
        items: list[ModelCatalogItem] = []
        if provider == "openrouter":
            for item in payload.get("data", [])[:500]:
                pricing = item.get("pricing") or {}
                prompt_price = pricing.get("prompt")
                completion_price = pricing.get("completion")
                free = (
                    str(prompt_price) in {"0", "0.0", "0.000000"}
                    and str(completion_price) in {"0", "0.0", "0.000000"}
                    if prompt_price is not None and completion_price is not None
                    else None
                )
                items.append(ModelCatalogItem(
                    id=str(item.get("id", "")),
                    name=str(item.get("name") or item.get("id", "")),
                    free=free,
                    context_length=item.get("context_length"),
                ))
        else:
            for item in payload.get("models", [])[:500]:
                model_id = str(item.get("name", ""))
                if model_id:
                    items.append(ModelCatalogItem(id=model_id, name=model_id, free=None))
        items = [item for item in items if item.id]
        return ModelCatalogResponse(provider=provider, retrieved_at=datetime.now(UTC), items=items)
    except HTTPException:
        raise
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        raise HTTPException(502, "Could not retrieve the provider model catalog.")
