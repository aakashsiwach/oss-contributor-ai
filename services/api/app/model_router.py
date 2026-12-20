"""Bounded per-user primary/fallback model routing primitives.

The caller must load credentials from rows owned by the authenticated user. This
module deliberately accepts resolved provider adapters and never reads global keys.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai_provider_store import UserAIProvider
from app.crypto import DecryptionError, TokenCipher
from app.models import ModelUsageEvent
from app.provider_adapters import (
    AnthropicModelProvider,
    OpenAICompatibleModelProvider,
    ProviderConnectionError,
    ProviderHTTPError,
    ProviderInvalidResponseError,
    ProviderRefusalError,
    fetch_model_catalog,
    get_spec,
    parse_bedrock_credentials,
    parse_json_object,
)
from app.provider_security import (
    UnsafeProviderEndpoint,
    validate_ollama_base_url,
    validate_public_https_base_url,
)
from app.task_planner import OllamaModelProvider


class CompletionProvider(Protocol):
    name: str

    async def generate_plan_json(
        self, *, system_prompt: str, user_payload: dict[str, Any]
    ) -> dict[str, Any]: ...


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
    latency_ms: int


class ModelRouteExhausted(RuntimeError):
    """All configured retryable model targets failed."""

    def __init__(
        self,
        message: str,
        failures: list[tuple[str, str, BaseException]] | None = None,
        *,
        latency_ms: int = 0,
        attempts: int = 0,
    ) -> None:
        super().__init__(message)
        self.failures = failures or []
        self.latency_ms = max(0, latency_ms)
        self.attempts = max(0, attempts)


_HTTP_STATUS_HINTS = {
    401: "key rejected",
    402: "out of credit",
    403: "access denied",
    404: "model or endpoint not found",
    429: "throttled or out of quota",
}


def describe_model_failure(error: BaseException) -> str:
    """Explain a coding-run failure without provider response bodies or model output."""
    if isinstance(error, ModelRouteExhausted) and error.failures:
        return "; ".join(
            f"{provider} ({model}): {describe_model_failure(failure)}"
            for provider, model, failure in error.failures
        )
    if isinstance(error, ProviderConnectionError):
        return "timed out" if error.timed_out else "could not be reached"
    if isinstance(error, ProviderHTTPError):
        hint = _HTTP_STATUS_HINTS.get(error.status_code)
        return f"HTTP {error.status_code}" + (f", {hint}" if hint else "")
    if isinstance(error, TimeoutError):
        return "did not finish within the time limit"
    if isinstance(error, httpx.HTTPStatusError):
        return f"HTTP {error.response.status_code} from {error.request.url.host}"
    # Only messages written by this codebase; subclasses may quote model output.
    if type(error) in {ValueError, ProviderInvalidResponseError, ProviderRefusalError}:
        return str(error)[:200].rstrip(".")
    return type(error).__name__


def is_retryable_provider_error(error: BaseException) -> bool:
    """Retry only transient transport, throttling, and upstream server failures."""
    if isinstance(error, (ProviderConnectionError, ProviderInvalidResponseError, TimeoutError)):
        return True
    if isinstance(error, ProviderHTTPError):
        # A 404 from a validated provider endpoint usually means the selected model
        # is no longer available. Try the next bounded candidate; auth/permission
        # failures remain non-retryable.
        return (
            error.retryable
            or error.status_code == 404
            or (error.provider == "openrouter" and error.status_code == 402)
        )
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
    max_total_seconds: float = 90.0,
) -> RouteResult:
    """Try primary then ordered fallbacks; never fallback on auth or bad-request errors."""
    if max_attempts < 1 or max_attempts > 3:
        raise ValueError("max_attempts must be between 1 and 3")
    if max_total_seconds <= 0 or max_total_seconds > 300:
        raise ValueError("max_total_seconds must be between 0 and 300")
    targets = [primary, *fallbacks[:2]]
    failures: list[tuple[str, str, BaseException]] = []
    attempts = 0
    started_at = time.monotonic()
    current = primary
    try:
        async with asyncio.timeout(max_total_seconds):
            for target in targets:
                current = target
                for _ in range(max_attempts):
                    attempts += 1
                    try:
                        output = await target.adapter.generate_plan_json(
                            system_prompt=system_prompt,
                            user_payload=user_payload,
                        )
                        if not isinstance(output, dict):
                            raise TypeError("Provider returned a non-object response.")
                        return RouteResult(
                            output=output,
                            provider=target.provider,
                            model=target.model,
                            fallback_used=target is not primary,
                            attempts=attempts,
                            latency_ms=int((time.monotonic() - started_at) * 1000),
                        )
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        failures.append((target.provider, target.model, exc))
                        if not is_retryable_provider_error(exc):
                            raise
    except TimeoutError as exc:
        # Keep the earlier failures, and name the target the overall limit cut off.
        raise ModelRouteExhausted(
            "The configured model targets did not finish within the time limit.",
            [*failures, (current.provider, current.model, exc)],
            latency_ms=int((time.monotonic() - started_at) * 1000),
            attempts=attempts,
        ) from exc
    raise ModelRouteExhausted(
        "All configured model targets are temporarily unavailable.",
        failures,
        latency_ms=int((time.monotonic() - started_at) * 1000),
        attempts=attempts,
    ) from (failures[-1][2] if failures else None)


class BedrockConverseModelProvider:
    """AWS Bedrock Converse adapter using per-user IAM credentials."""

    name = "bedrock"

    def __init__(
        self,
        *,
        credentials: dict[str, str],
        model_name: str,
        timeout_seconds: float,
        max_output_tokens: int | None = None,
    ) -> None:
        self._credentials = credentials
        self._model_name = model_name
        self._timeout = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self.last_usage: dict[str, Any] = {}

    async def generate_plan_json(
        self, *, system_prompt: str, user_payload: dict[str, Any]
    ) -> dict[str, Any]:
        def invoke() -> dict[str, Any]:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "bedrock-runtime",
                config=Config(
                    connect_timeout=3,
                    read_timeout=self._timeout,
                    retries={"max_attempts": 1, "mode": "standard"},
                ),
                **self._credentials,
            )
            response = client.converse(
                modelId=self._model_name,
                system=[{"text": system_prompt + "\\n\\nReturn a single valid JSON object only."}],
                messages=[
                    {
                        "role": "user",
                        "content": [{"text": json.dumps(user_payload, ensure_ascii=False)}],
                    }
                ],
                inferenceConfig={
                    "temperature": 0.1,
                    **(
                        {"maxTokens": self._max_output_tokens}
                        if self._max_output_tokens is not None
                        else {}
                    ),
                },
            )
            content = response.get("output", {}).get("message", {}).get("content", [])
            text = "".join(item.get("text", "") for item in content if isinstance(item, dict))
            usage = response.get("usage") or {}
            self.last_usage = {
                "prompt_tokens": int(usage.get("inputTokens") or 0),
                "completion_tokens": int(usage.get("outputTokens") or 0),
                "total_tokens": int(usage.get("totalTokens") or 0),
                "prompt_tokens_reported": usage.get("inputTokens") is not None,
                "completion_tokens_reported": usage.get("outputTokens") is not None,
                "total_tokens_reported": usage.get("totalTokens") is not None,
                "cost_usd": 0.0,
                "cost_reported": False,
                "source": "bedrock",
            }
            return parse_json_object(text)

        try:
            return await asyncio.wait_for(asyncio.to_thread(invoke), timeout=self._timeout)
        except TimeoutError as exc:
            raise ProviderConnectionError("bedrock", timed_out=True) from exc
        except (ValueError, TypeError):
            raise
        except Exception as exc:
            status_code = (
                getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            )
            if status_code:
                raise ProviderHTTPError("bedrock", int(status_code)) from exc
            raise ProviderConnectionError("bedrock", timed_out=False) from exc


def load_user_model_targets(
    session: Session,
    *,
    user_id: Any,
    cipher: TokenCipher | None,
    timeout_seconds: float = 30.0,
    max_output_tokens: int | None = None,
    model_overrides: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ModelTarget]:
    """Resolve enabled provider adapters using only the signed-in user's rows."""
    rows = session.scalars(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user_id,
            UserAIProvider.enabled.is_(True),
            UserAIProvider.last_validation_status == "valid",
        )
    ).all()
    targets: list[ModelTarget] = []
    overrides = model_overrides or {}
    # Resolve primary and fallback providers in the authenticated user's configured order.
    for row in sorted(rows, key=lambda item: (item.priority, item.provider)):
        model_name = overrides.get(row.provider, row.selected_model)
        if not model_name or len(model_name) > 200 or any(ord(char) < 32 for char in model_name):
            continue
        try:
            spec = get_spec(row.provider)
        except ValueError:
            continue  # a provider removed from the registry
        if spec.kind == "ollama":
            if not row.base_url:
                continue
            try:
                safe_base_url = validate_ollama_base_url(row.base_url)
            except UnsafeProviderEndpoint:
                # Skip any endpoint that no longer passes the egress policy.
                continue
            adapter: CompletionProvider = OllamaModelProvider(
                base_url=safe_base_url,
                model_name=model_name,
                timeout_seconds=timeout_seconds,
                max_output_tokens=max_output_tokens,
            )
        else:
            safe_base_url = None
            if row.provider == "freellmapi":
                try:
                    safe_base_url = validate_public_https_base_url(
                        row.base_url,
                        provider_label="FreeLLMAPI",
                        required_path_suffix="/v1",
                    )
                except UnsafeProviderEndpoint:
                    # Revalidate at execution time; invalid endpoints fail closed.
                    continue
            if cipher is None or not row.encrypted_api_key:
                continue
            try:
                key = cipher.decrypt(row.encrypted_api_key)
            except DecryptionError:
                continue
            if spec.kind == "bedrock":
                try:
                    credentials = parse_bedrock_credentials(key)
                except (ValueError, TypeError):
                    continue
                adapter = BedrockConverseModelProvider(
                    credentials=credentials,
                    model_name=model_name,
                    timeout_seconds=timeout_seconds,
                    max_output_tokens=max_output_tokens,
                )
            elif spec.kind == "anthropic":
                adapter = AnthropicModelProvider(
                    api_key=key,
                    model_name=model_name,
                    timeout_seconds=timeout_seconds,
                    max_output_tokens=max_output_tokens,
                )
            else:
                adapter = OpenAICompatibleModelProvider(
                    provider=row.provider,
                    api_key=key,
                    model_name=model_name,
                    timeout_seconds=timeout_seconds,
                    max_output_tokens=max_output_tokens,
                    transport=transport,
                    base_url_override=safe_base_url,
                )
        targets.append(ModelTarget(row.provider, model_name, adapter))
        if row.provider == "openrouter" and model_name != "openrouter/free":
            # OpenRouter's free router selects only currently available zero-price models.
            # It reuses this user's encrypted OpenRouter key; no platform key is introduced.
            targets.append(
                ModelTarget(
                    row.provider,
                    "openrouter/free",
                    OpenAICompatibleModelProvider(
                        provider=row.provider,
                        api_key=key,
                        model_name="openrouter/free",
                        timeout_seconds=timeout_seconds,
                        max_output_tokens=max_output_tokens,
                        transport=transport,
                    ),
                )
            )
    return targets


class FallbackModelProvider:
    """Adapter compatible with the task planner's ModelProvider protocol."""

    name = "user-configured-router"

    def __init__(
        self,
        targets: list[ModelTarget],
        *,
        max_attempts: int = 1,
        max_total_seconds: float = 90.0,
    ) -> None:
        if not targets:
            raise ValueError("No enabled user AI provider is configured.")
        self._targets = targets
        self._max_attempts = max_attempts
        self._max_total_seconds = max_total_seconds
        self.last_usage: dict[str, Any] = {}
        self.last_route: RouteResult | None = None
        self.last_failures: list[tuple[str, str, BaseException]] = []
        self.total_attempts = 0
        # Totals across calls, so a schema-repair request does not hide the first one's cost.
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.total_tokens = 0
        self.total_cost_usd = 0.0
        self.total_latency_ms = 0
        self.usage_calls = 0
        self.prompt_tokens_reported = True
        self.completion_tokens_reported = True
        self.total_tokens_reported = True
        self.all_costs_reported = True

    async def generate_plan_json(
        self, *, system_prompt: str, user_payload: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            result = await generate_with_fallback(
                primary=self._targets[0],
                fallbacks=self._targets[1:],
                system_prompt=system_prompt,
                user_payload=user_payload,
                max_attempts=self._max_attempts,
                max_total_seconds=self._max_total_seconds,
            )
        except ModelRouteExhausted as exc:
            self.last_failures = list(exc.failures)
            self.total_latency_ms += exc.latency_ms
            self.total_attempts += exc.attempts
            raise
        self.last_failures = []
        self.total_attempts += int(getattr(result, "attempts", 1) or 1)
        self.name = f"{result.provider}:{result.model}"
        target = next(
            (
                item
                for item in self._targets
                if item.provider == result.provider and item.model == result.model
            ),
            None,
        )
        usage = getattr(target.adapter, "last_usage", {}) if target is not None else {}
        self.last_usage = dict(usage or {})
        self.last_route = result
        self.total_prompt_tokens += int(self.last_usage.get("prompt_tokens") or 0)
        self.total_completion_tokens += int(self.last_usage.get("completion_tokens") or 0)
        self.total_tokens += int(self.last_usage.get("total_tokens") or 0)
        self.total_cost_usd += float(self.last_usage.get("cost_usd") or 0.0)
        self.prompt_tokens_reported = self.prompt_tokens_reported and bool(
            self.last_usage.get("prompt_tokens_reported")
        )
        self.completion_tokens_reported = self.completion_tokens_reported and bool(
            self.last_usage.get("completion_tokens_reported")
        )
        self.total_tokens_reported = self.total_tokens_reported and bool(
            self.last_usage.get("total_tokens_reported")
        )
        self.all_costs_reported = self.all_costs_reported and bool(
            self.last_usage.get("cost_reported")
        )
        self.usage_calls += 1
        self.total_latency_ms += result.latency_ms
        return result.output


def prioritize_agent_model_targets(
    targets: list[ModelTarget],
    *,
    primary_provider: str,
    primary_model: str | None = None,
    fallback_enabled: bool,
) -> list[ModelTarget]:
    """Put the exact profile-selected model first and honor its fallback policy."""
    primary = next(
        (
            target
            for target in targets
            if target.provider == primary_provider
            and (primary_model is None or target.model == primary_model)
        ),
        None,
    )
    if primary is None:
        return []
    if not fallback_enabled:
        # A profile explicitly selecting a free OpenRouter model may fall back only to
        # OpenRouter's zero-price router. Do not broaden this exception to paid models
        # or other providers; general fallback remains an explicit profile preference.
        if primary.provider == "openrouter" and primary.model.endswith(":free"):
            free_router = next(
                (
                    target
                    for target in targets
                    if target.provider == "openrouter" and target.model == "openrouter/free"
                ),
                None,
            )
            if free_router is not None and free_router is not primary:
                return [primary, free_router]
        return [primary]
    return [primary, *(target for target in targets if target is not primary)]


def rank_free_model_catalog(
    catalog: list[dict[str, Any]],
    usage_events: list[ModelUsageEvent],
) -> list[dict[str, Any]]:
    """Rank catalog-confirmed free models using this user's role-specific outcomes."""
    ranked: list[tuple[float, float, int, dict[str, Any]]] = []
    for index, item in enumerate(catalog):
        model_id = str(item.get("id") or "")
        if not model_id or item.get("free") is not True:
            continue
        events = [
            event
            for event in usage_events
            if event.provider.startswith("freellmapi")
            and (event.requested_model == model_id or event.served_model == model_id)
        ]
        if events:
            completed = sum(event.status == "completed" for event in events)
            success_rate = (completed + 1) / (len(events) + 2)
            average_latency = sum(max(0, event.latency_ms) for event in events) / len(events)
        else:
            success_rate, average_latency = 0.5, 0.0
        ranked.append((success_rate, -average_latency, -index, item))

    ranked.sort(key=lambda entry: (entry[0], entry[1], entry[2]), reverse=True)
    return [entry[3] for entry in ranked]


async def load_agent_model_targets(
    session: Session,
    *,
    user_id: Any,
    cipher: TokenCipher | None,
    agent_role: str,
    primary_provider: str | None,
    primary_model: str | None,
    fallback_enabled: bool,
    timeout_seconds: float = 30.0,
    max_output_tokens: int | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ModelTarget]:
    """Resolve the configured primary plus usage-ranked, catalog-confirmed free fallbacks."""
    # The profile-free built-in route prefers FreeLLMAPI. If that is not configured,
    # allow a validated OpenRouter connection only when the selected model is explicitly
    # free; the exact model stays primary and the same-account free router is the only
    # fallback. A saved paid model never becomes eligible by default.
    gateway = session.scalar(
        select(UserAIProvider).where(
            UserAIProvider.user_id == user_id,
            UserAIProvider.provider == "freellmapi",
            UserAIProvider.enabled.is_(True),
            UserAIProvider.last_validation_status == "valid",
            UserAIProvider.encrypted_api_key.is_not(None),
            UserAIProvider.base_url.is_not(None),
        )
    )
    if primary_provider is None and gateway is None:
        free_openrouter = session.scalars(
            select(UserAIProvider)
            .where(
                UserAIProvider.user_id == user_id,
                UserAIProvider.provider == "openrouter",
                UserAIProvider.enabled.is_(True),
                UserAIProvider.last_validation_status == "valid",
                UserAIProvider.encrypted_api_key.is_not(None),
                (
                    (UserAIProvider.selected_model == "openrouter/free")
                    | UserAIProvider.selected_model.like("%:free")
                ),
            )
            .order_by(UserAIProvider.priority.asc(), UserAIProvider.provider.asc())
        ).first()
        if free_openrouter is not None:
            primary_provider = "openrouter"
            primary_model = free_openrouter.selected_model
            fallback_enabled = False

    overrides = {primary_provider: primary_model} if primary_provider and primary_model else None
    configured = load_user_model_targets(
        session,
        user_id=user_id,
        cipher=cipher,
        timeout_seconds=timeout_seconds,
        max_output_tokens=max_output_tokens,
        model_overrides=overrides,
        transport=transport,
    )
    ordered = (
        prioritize_agent_model_targets(
            configured,
            primary_provider=primary_provider,
            primary_model=primary_model,
            fallback_enabled=fallback_enabled,
        )
        if primary_provider
        else []
    )
    primary = next(
        (
            target
            for target in configured
            if primary_provider
            and target.provider == primary_provider
            and (primary_model is None or target.model == primary_model)
        ),
        None,
    )
    # prioritize_agent_model_targets has already enforced the profile's fallback
    # policy, including the narrowly scoped zero-cost OpenRouter free-model fallback.
    other_targets = [target for target in ordered if target is not primary]

    free_targets: list[ModelTarget] = []
    catalog: list[dict[str, Any]] = []
    catalog_loaded = False
    if (
        (fallback_enabled or primary_provider is None)
        and gateway is not None
        and cipher is not None
        and gateway.encrypted_api_key
        and gateway.base_url
    ):
        try:
            key = cipher.decrypt(gateway.encrypted_api_key)
            safe_base_url = validate_public_https_base_url(
                gateway.base_url,
                provider_label="FreeLLMAPI",
                required_path_suffix="/v1",
            )
            catalog = await fetch_model_catalog(
                "freellmapi",
                api_key=key,
                base_url=safe_base_url,
                transport=transport,
            )
            catalog_loaded = True
            usage_events = session.scalars(
                select(ModelUsageEvent)
                .where(
                    ModelUsageEvent.user_id == user_id,
                    ModelUsageEvent.agent_role == agent_role,
                )
                .order_by(ModelUsageEvent.created_at.desc())
                .limit(200)
            ).all()
            for item in rank_free_model_catalog(catalog, usage_events)[:8]:
                model_id = str(item["id"])
                if primary_provider == "freellmapi" and model_id == primary_model:
                    continue
                adapter = OpenAICompatibleModelProvider(
                    provider="freellmapi",
                    api_key=key,
                    model_name=model_id,
                    timeout_seconds=timeout_seconds,
                    max_output_tokens=max_output_tokens,
                    transport=transport,
                    base_url_override=safe_base_url,
                )
                free_targets.append(ModelTarget("freellmapi", model_id, adapter))
        except (
            DecryptionError,
            UnsafeProviderEndpoint,
            ProviderConnectionError,
            ProviderHTTPError,
            ValueError,
            TypeError,
        ):
            # A stale gateway must not break an otherwise valid primary route.
            free_targets = []
            catalog_loaded = False

    if (
        primary is not None
        and primary.provider == "freellmapi"
        and catalog_loaded
        and not any(item.get("id") == primary.model for item in catalog)
    ):
        primary = None

    candidates: list[ModelTarget] = []
    if primary is not None:
        candidates.append(primary)
    elif free_targets:
        candidates.append(free_targets.pop(0))
    elif other_targets:
        candidates.append(other_targets.pop(0))
    candidates.extend(free_targets)
    candidates.extend(other_targets)

    unique: list[ModelTarget] = []
    seen: set[tuple[str, str]] = set()
    for target in candidates:
        key = (target.provider, target.model)
        if key not in seen:
            seen.add(key)
            unique.append(target)
        if len(unique) == 3:
            break
    return unique
