"""Bounded per-user primary/fallback model routing primitives.

The caller must load credentials from rows owned by the authenticated user. This
module deliberately accepts resolved provider adapters and never reads global keys.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_provider_store import UserAIProvider
from app.crypto import DecryptionError, TokenCipher
from app.task_planner import OllamaModelProvider, OpenRouterModelProvider


class CompletionProvider(Protocol):
    name: str

    async def generate_plan_json(self, *, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ModelTarget:
    provider: str
    model: str
    adapter: CompletionProvider


@dataclass(frozen=True)
class RouteResult:
    output: dict[str, Any]
    provider: str
    model: str
    fallback_used: bool
    attempts: int


class ModelRouteExhausted(RuntimeError):
    """All configured retryable model targets failed."""


def is_retryable_provider_error(error: BaseException) -> bool:
    """Retry only transient transport, throttling, and upstream server failures."""
    if isinstance(error, (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError)):
        return True
    if isinstance(error, httpx.HTTPStatusError):
        return error.response.status_code == 429 or 500 <= error.response.status_code <= 599
    return False


async def generate_with_fallback(
    *,
    primary: ModelTarget,
    fallbacks: list[ModelTarget],
    system_prompt: str,
    user_payload: dict[str, Any],
    max_attempts: int = 1,
) -> RouteResult:
    """Try primary then ordered fallbacks; never fallback on auth or bad-request errors."""
    if max_attempts < 1 or max_attempts > 3:
        raise ValueError("max_attempts must be between 1 and 3")
    targets = [primary, *fallbacks[:2]]
    failures: list[BaseException] = []
    attempts = 0
    for target in targets:
        for _ in range(max_attempts):
            attempts += 1
            try:
                output = await target.adapter.generate_plan_json(
                    system_prompt=system_prompt,
                    user_payload=user_payload,
                )
                if not isinstance(output, dict):
                    raise ValueError("Provider returned a non-object response.")
                return RouteResult(
                    output=output,
                    provider=target.provider,
                    model=target.model,
                    fallback_used=target is not primary,
                    attempts=attempts,
                )
            except BaseException as exc:
                # Cancellation must always propagate; do not convert it into fallback.
                if isinstance(exc, asyncio.CancelledError):
                    raise
                failures.append(exc)
                if not is_retryable_provider_error(exc):
                    raise
    raise ModelRouteExhausted("All configured model targets are temporarily unavailable.") from (failures[-1] if failures else None)


def load_user_model_targets(
    session: Session,
    *,
    user_id: Any,
    cipher: TokenCipher | None,
    timeout_seconds: float = 30.0,
) -> list[ModelTarget]:
    """Resolve enabled provider adapters using only the signed-in user's rows."""
    rows = session.scalars(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user_id,
            UserAIProvider.enabled.is_(True),
        )
    ).all()
    targets: list[ModelTarget] = []
    # Stable provider ordering until an explicit per-user priority column is introduced.
    for row in sorted(rows, key=lambda item: (0 if item.provider == "openrouter" else 1, item.provider)):
        if row.provider == "openrouter":
            if cipher is None or not row.encrypted_api_key:
                continue
            try:
                key = cipher.decrypt(row.encrypted_api_key)
            except DecryptionError:
                continue
            adapter = OpenRouterModelProvider(
                api_key=key, model_name=row.selected_model, timeout_seconds=timeout_seconds
            )
        elif row.provider == "ollama" and row.base_url:
            adapter = OllamaModelProvider(
                base_url=row.base_url, model_name=row.selected_model, timeout_seconds=timeout_seconds
            )
        else:
            continue
        targets.append(ModelTarget(row.provider, row.selected_model, adapter))
    return targets


class FallbackModelProvider:
    """Adapter compatible with the task planner's ModelProvider protocol."""

    name = "user-configured-router"

    def __init__(self, targets: list[ModelTarget], *, max_attempts: int = 1) -> None:
        if not targets:
            raise ValueError("No enabled user AI provider is configured.")
        self._targets = targets
        self._max_attempts = max_attempts

    async def generate_plan_json(self, *, system_prompt: str, user_payload: dict[str, Any]) -> dict[str, Any]:
        result = await generate_with_fallback(
            primary=self._targets[0],
            fallbacks=self._targets[1:],
            system_prompt=system_prompt,
            user_payload=user_payload,
            max_attempts=self._max_attempts,
        )
        self.name = f"{result.provider}:{result.model}"
        return result.output
