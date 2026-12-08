"""Registry of supported AI providers plus their completion and model-catalog adapters.

Security model:
- Hosted providers use fixed, hardcoded HTTPS base URLs. Users supply only an API key.
- Ollama and FreeLLMAPI accept user-supplied endpoints; both are validated by
  ``provider_security`` and revalidated before outbound model requests.
- API keys come from the signed-in user's encrypted row and never appear in errors,
  logs, or responses. FreeLLMAPI gateway credentials are never shared across users.

Adapters raise ``ProviderHTTPError`` / ``ProviderConnectionError`` instead of
library-specific exceptions, so the router can classify retryable failures the
same way for every provider.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Literal

import anthropic
import httpx

ProviderKind = Literal["openai_compatible", "anthropic", "ollama", "bedrock"]

JSON_INSTRUCTION = (
    "\n\nRespond with a single valid JSON object only. Do not wrap it in Markdown "
    "code fences and do not add any text before or after it."
)
CATALOG_LIMIT = 500
MAX_CATALOG_BYTES = 2_000_000
CATALOG_TIMEOUT = httpx.Timeout(8.0, connect=3.0)


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    label: str
    kind: ProviderKind
    base_url: str | None
    requires_api_key: bool
    key_placeholder: str
    key_url: str
    default_model: str
    description: str


PROVIDERS: dict[str, ProviderSpec] = {
    spec.id: spec
    for spec in (
        ProviderSpec(
            id="openrouter",
            label="OpenRouter",
            kind="openai_compatible",
            base_url="https://openrouter.ai/api/v1",
            requires_api_key=True,
            key_placeholder="sk-or-...",
            key_url="https://openrouter.ai/keys",
            default_model="",
            description="One key for hundreds of models from many vendors, including free ones.",
        ),
        ProviderSpec(
            id="anthropic",
            label="Anthropic (Claude)",
            kind="anthropic",
            base_url=None,  # official SDK default endpoint
            requires_api_key=True,
            key_placeholder="sk-ant-...",
            key_url="https://console.anthropic.com/settings/keys",
            default_model="claude-opus-5-5",
            description="Claude models through the Anthropic API.",
        ),
        ProviderSpec(
            id="openai",
            label="OpenAI",
            kind="openai_compatible",
            base_url="https://api.openai.com/v1",
            requires_api_key=True,
            key_placeholder="sk-...",
            key_url="https://platform.openai.com/api-keys",
            default_model="",
            description="GPT and reasoning models through the OpenAI API.",
        ),
        ProviderSpec(
            id="gemini",
            label="Google Gemini",
            kind="openai_compatible",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            requires_api_key=True,
            key_placeholder="AIza...",
            key_url="https://aistudio.google.com/apikey",
            default_model="",
            description="Gemini models through Google AI Studio's OpenAI-compatible API.",
        ),
        ProviderSpec(
            id="groq",
            label="Groq",
            kind="openai_compatible",
            base_url="https://api.groq.com/openai/v1",
            requires_api_key=True,
            key_placeholder="gsk_...",
            key_url="https://console.groq.com/keys",
            default_model="",
            description="Fast inference for open-weight models.",
        ),
        ProviderSpec(
            id="mistral",
            label="Mistral AI",
            kind="openai_compatible",
            base_url="https://api.mistral.ai/v1",
            requires_api_key=True,
            key_placeholder="Mistral API key",
            key_url="https://console.mistral.ai/api-keys",
            default_model="",
            description="Mistral and Codestral models.",
        ),
        ProviderSpec(
            id="deepseek",
            label="DeepSeek",
            kind="openai_compatible",
            base_url="https://api.deepseek.com",
            requires_api_key=True,
            key_placeholder="sk-...",
            key_url="https://platform.deepseek.com/api_keys",
            default_model="",
            description="DeepSeek chat and reasoning models.",
        ),
        ProviderSpec(
            id="xai",
            label="xAI (Grok)",
            kind="openai_compatible",
            base_url="https://api.x.ai/v1",
            requires_api_key=True,
            key_placeholder="xai-...",
            key_url="https://console.x.ai",
            default_model="",
            description="Grok models through the xAI API.",
        ),
        ProviderSpec(
            id="together",
            label="Together AI",
            kind="openai_compatible",
            base_url="https://api.together.xyz/v1",
            requires_api_key=True,
            key_placeholder="Together API key",
            key_url="https://api.together.ai/settings/api-keys",
            default_model="",
            description="Hosted open-weight models (Llama, Qwen, DeepSeek and more).",
        ),
        ProviderSpec(
            id="bedrock",
            label="Amazon Bedrock",
            kind="bedrock",
            base_url=None,
            requires_api_key=True,
            key_placeholder='{"access_key_id":"...","secret_access_key":"...","region":"us-east-1"}',
            key_url="https://console.aws.amazon.com/bedrock/",
            default_model="",
            description="AWS Bedrock using IAM access key, secret key, optional session token, and region. Credentials are encrypted at rest.",
        ),
        ProviderSpec(
            id="ollama",
            label="Ollama (self-hosted)",
            kind="ollama",
            base_url=None,  # user-supplied, public HTTPS only
            requires_api_key=False,
            key_placeholder="",
            key_url="https://ollama.com/download",
            default_model="",
            description=(
                "Your own Ollama server. It must be reachable from the internet over "
                "HTTPS; a localhost URL points at this API server, not your computer."
            ),
        ),
        ProviderSpec(
            id="freellmapi",
            label="FreeLLMAPI",
            kind="openai_compatible",
            base_url=None,  # user-owned gateway; validated before every outbound request
            requires_api_key=True,
            key_placeholder="freellmapi-...",
            key_url="https://github.com/tashfeenahmed/freellmapi#quick-start",
            default_model="",
            description=(
                "Your own FreeLLMAPI gateway. Connect its HTTPS /v1 endpoint and unified "
                "API key to route across the providers configured in that gateway."
            ),
        ),
    )
}

ProviderName = Literal[
    "freellmapi",
    "openrouter",
    "anthropic",
    "openai",
    "gemini",
    "groq",
    "mistral",
    "deepseek",
    "xai",
    "together",
    "bedrock",
    "ollama",
]


def get_spec(provider: str) -> ProviderSpec:
    try:
        return PROVIDERS[provider]
    except KeyError as exc:  # pragma: no cover - path params are Literal-validated
        raise ValueError(f"Unsupported provider '{provider}'.") from exc


def public_registry() -> list[dict[str, Any]]:
    """Provider metadata safe to send to the browser."""
    return [asdict(spec) for spec in PROVIDERS.values()]


# --- Normalized errors -------------------------------------------------------------------


class ProviderHTTPError(Exception):
    """The provider answered with an HTTP error status."""

    def __init__(self, provider: str, status_code: int) -> None:
        super().__init__(f"{provider} returned HTTP {status_code}")
        self.provider = provider
        self.status_code = status_code

    @property
    def retryable(self) -> bool:
        return self.status_code in (408, 429) or self.status_code >= 500


class ProviderConnectionError(Exception):
    """The provider could not be reached or did not answer in time."""

    def __init__(self, provider: str, *, timed_out: bool) -> None:
        super().__init__(f"{provider} {'timed out' if timed_out else 'was unreachable'}")
        self.provider = provider
        self.timed_out = timed_out


class ProviderRefusalError(Exception):
    """The model declined the request (not retryable with the same input)."""


class ProviderInvalidResponseError(Exception):
    """The provider returned a response that did not satisfy the structured-output contract."""


def describe_provider_error(exc: BaseException, label: str) -> tuple[int, str, str]:
    """Map a provider failure to ``(http_status, user_message, validation_status)``.

    Messages are actionable but never echo provider response bodies or secrets.
    """
    if isinstance(exc, ProviderConnectionError):
        if exc.timed_out:
            return 504, f"{label} did not respond in time. Try again shortly.", "failed"
        return 502, f"Could not reach {label}. Check the URL and that it is online.", "failed"
    if isinstance(exc, ProviderHTTPError):
        code = exc.status_code
        if code == 401:
            return (
                422,
                (
                    f"{label} rejected the API key (401). Check that you pasted the whole "
                    "key and that it has not been revoked."
                ),
                "invalid_credentials",
            )
        if code == 402:
            return (
                422,
                f"{label} reports a billing problem (402). Add credit or a payment method.",
                "invalid_credentials",
            )
        if code == 403:
            return (
                422,
                (
                    f"{label} denied access (403). The key may lack API permission or the "
                    "account may not have access to this resource."
                ),
                "invalid_credentials",
            )
        if code == 404:
            return (
                422,
                f"{label} endpoint or model was not found (404). Check the URL and model.",
                "failed",
            )
        if code == 429:
            return (
                429,
                f"{label} rate-limited the request or the account quota is used up (429).",
                "failed",
            )
        if code >= 500:
            return 502, f"{label} is having problems ({code}). Try again later.", "failed"
        return 502, f"{label} rejected the request ({code}).", "failed"
    return 502, f"{label} returned an unexpected response.", "failed"


# --- JSON handling -----------------------------------------------------------------------


def parse_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from model output, tolerating Markdown fences or preambles."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else ""
        cleaned = cleaned.rsplit("```", 1)[0].strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("Model output did not contain a JSON object.") from None
        value = json.loads(cleaned[start : end + 1])
    if not isinstance(value, dict):
        raise TypeError("Model output was not a JSON object.")
    return value


def _safe_float(value: Any) -> float:
    try:
        number = float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, number) if math.isfinite(number) else 0.0


# --- OpenAI-compatible -------------------------------------------------------------------


class OpenAICompatibleModelProvider:
    """JSON completions against a registered or validated OpenAI-compatible endpoint."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        model_name: str,
        timeout_seconds: float,
        max_output_tokens: int | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        base_url_override: str | None = None,
    ) -> None:
        spec = get_spec(provider)
        if spec.kind != "openai_compatible":
            raise ValueError(f"{provider} is not an OpenAI-compatible provider.")
        if provider == "freellmapi":
            if not base_url_override:
                raise ValueError("FreeLLMAPI requires a validated gateway base URL.")
            resolved_base_url = base_url_override.rstrip("/")
        else:
            if base_url_override is not None or not spec.base_url:
                raise ValueError(f"{provider} uses its fixed API endpoint.")
            resolved_base_url = spec.base_url
        self.name = provider
        self._base_url = resolved_base_url
        self._api_key = api_key
        self._model_name = model_name
        self._timeout = timeout_seconds
        self._max_output_tokens = max_output_tokens
        self._transport = transport
        self.last_usage: dict[str, Any] = {}

    def _body(self, system_prompt: str, user_payload: dict[str, Any], json_mode: bool) -> dict:
        body: dict[str, Any] = {
            "model": self._model_name,
            "messages": [
                {"role": "system", "content": system_prompt + JSON_INSTRUCTION},
                {"role": "user", "content": json.dumps(user_payload)},
            ],
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if self._max_output_tokens is not None:
            # OpenAI's current models take max_completion_tokens; the others take max_tokens.
            key = "max_completion_tokens" if self.name == "openai" else "max_tokens"
            body[key] = self._max_output_tokens
        return body

    async def generate_plan_json(
        self, *, system_prompt: str, user_payload: dict[str, Any]
    ) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, follow_redirects=False, transport=self._transport
            ) as client:
                url = f"{self._base_url}/chat/completions"
                response = await client.post(
                    url, headers=headers, json=self._body(system_prompt, user_payload, True)
                )
                if response.status_code == 400:
                    # Some models reject response_format; the prompt still asks for JSON.
                    response = await client.post(
                        url, headers=headers, json=self._body(system_prompt, user_payload, False)
                    )
        except httpx.TimeoutException as exc:
            raise ProviderConnectionError(self.name, timed_out=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderConnectionError(self.name, timed_out=False) from exc
        if response.is_error:
            raise ProviderHTTPError(self.name, response.status_code)
        try:
            body = response.json()
            choice = body["choices"][0]
            if choice.get("finish_reason") == "length":
                raise ProviderInvalidResponseError(
                    f"{self.name} hit the output-token limit before finishing."
                )
            content = choice["message"]["content"] or ""
            parsed = parse_json_object(content)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            raise ProviderInvalidResponseError(
                f"{self.name} returned an invalid structured response."
            ) from exc
        usage = body.get("usage") or {}
        reported_cost = usage.get("cost")
        if reported_cost is None:
            reported_cost = usage.get("total_cost")
        self.last_usage = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "total_tokens": int(usage.get("total_tokens") or 0),
            "prompt_tokens_reported": usage.get("prompt_tokens") is not None,
            "completion_tokens_reported": usage.get("completion_tokens") is not None,
            "total_tokens_reported": usage.get("total_tokens") is not None,
            "cost_usd": _safe_float(reported_cost),
            "cost_reported": reported_cost is not None,
            "source": self.name,
            "served_model": str(body.get("model") or self._model_name),
            "routed_via": response.headers.get("X-Routed-Via")
            if self.name == "freellmapi"
            else None,
        }
        return parsed


# --- Anthropic (official SDK) ------------------------------------------------------------

AnthropicClientFactory = Callable[..., anthropic.AsyncAnthropic]


def _anthropic_client(api_key: str, timeout: float) -> anthropic.AsyncAnthropic:
    # Retries are owned by the model router, so the SDK's own retries are disabled.
    return anthropic.AsyncAnthropic(api_key=api_key, max_retries=0, timeout=timeout)


def _translate_anthropic_error(exc: Exception) -> Exception:
    if isinstance(exc, anthropic.APITimeoutError):
        return ProviderConnectionError("anthropic", timed_out=True)
    if isinstance(exc, anthropic.APIConnectionError):
        return ProviderConnectionError("anthropic", timed_out=False)
    if isinstance(exc, anthropic.APIStatusError):
        return ProviderHTTPError("anthropic", exc.status_code)
    return exc


class AnthropicModelProvider:
    """JSON completions through the official Anthropic SDK (Messages API)."""

    name = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str,
        timeout_seconds: float,
        max_output_tokens: int | None = None,
        client_factory: AnthropicClientFactory = _anthropic_client,
    ) -> None:
        self._api_key = api_key
        self._model_name = model_name
        self._timeout = timeout_seconds
        self._max_output_tokens = max_output_tokens or 16000
        self._client_factory = client_factory
        self.last_usage: dict[str, int | float | str] = {}

    async def generate_plan_json(
        self, *, system_prompt: str, user_payload: dict[str, Any]
    ) -> dict[str, Any]:
        try:
            async with self._client_factory(self._api_key, self._timeout) as client:
                message = await client.messages.create(
                    model=self._model_name,
                    max_tokens=self._max_output_tokens,
                    system=system_prompt + JSON_INSTRUCTION,
                    messages=[{"role": "user", "content": json.dumps(user_payload)}],
                )
        except anthropic.APIError as exc:
            raise _translate_anthropic_error(exc) from exc
        if message.stop_reason == "refusal":
            raise ProviderRefusalError("The model declined this request.")
        if message.stop_reason == "max_tokens":
            raise ValueError("Model output hit the output-token limit before finishing.")
        text = "".join(block.text for block in message.content if block.type == "text")
        input_tokens = int(message.usage.input_tokens or 0)
        output_tokens = int(message.usage.output_tokens or 0)
        self.last_usage = {
            "prompt_tokens": input_tokens,
            "completion_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
            "prompt_tokens_reported": True,
            "completion_tokens_reported": True,
            "total_tokens_reported": True,
            "cost_usd": 0.0,  # the Messages API does not report cost
            "source": "anthropic",
        }
        return parse_json_object(text)


# --- Model catalogs ----------------------------------------------------------------------


def parse_bedrock_credentials(api_key: str) -> dict[str, str]:
    """Parse an AWS credential bundle without exposing secret values in errors."""
    try:
        value = json.loads(api_key)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Amazon Bedrock credentials must be a JSON object.") from None
    if not isinstance(value, dict):
        raise TypeError("Amazon Bedrock credentials must be a JSON object.")
    access, secret, region, token = (
        value.get("access_key_id"),
        value.get("secret_access_key"),
        value.get("region"),
        value.get("session_token"),
    )
    if not all(isinstance(item, str) and item.strip() for item in (access, secret, region)):
        raise ValueError("Bedrock credentials require access_key_id, secret_access_key and region.")
    if token is not None and (not isinstance(token, str) or not token.strip()):
        raise ValueError("Bedrock session_token must be a non-empty string when provided.")
    if len(access) > 256 or len(secret) > 4096 or len(region) > 64 or (token and len(token) > 4096):
        raise ValueError("Bedrock credential field exceeds the supported length.")
    return {
        "aws_access_key_id": access.strip(),
        "aws_secret_access_key": secret.strip(),
        "region_name": region.strip(),
        **({"aws_session_token": token.strip()} if token else {}),
    }


async def fetch_model_catalog(
    provider: str,
    *,
    api_key: str | None,
    base_url: str | None,
    transport: httpx.AsyncBaseTransport | None = None,
    anthropic_factory: AnthropicClientFactory = _anthropic_client,
) -> list[dict[str, Any]]:
    """Return ``[{id, name, free, context_length}]`` from the provider's live catalog.

    A successful call also proves the credentials work. ``base_url`` is used only for
    user-owned Ollama and FreeLLMAPI endpoints and must pass outbound URL validation.
    """
    spec = get_spec(provider)
    if spec.kind == "bedrock":
        if not api_key:
            raise ProviderHTTPError(provider, 401)
        credentials = parse_bedrock_credentials(api_key)

        def list_bedrock_models() -> list[dict[str, Any]]:
            import boto3
            from botocore.config import Config
            from botocore.exceptions import BotoCoreError, ClientError

            client = boto3.client(
                "bedrock",
                config=Config(
                    connect_timeout=3,
                    read_timeout=5,
                    retries={"max_attempts": 1, "mode": "standard"},
                ),
                **credentials,
            )
            response = client.list_foundation_models(byOutputModality="TEXT")
            raw = response.get("modelSummaries", [])[:CATALOG_LIMIT]
            models = [
                {
                    "id": item["modelId"],
                    "name": item.get("modelName") or item["modelId"],
                    "free": None,
                    "context_length": None,
                }
                for item in raw
                if item.get("modelId")
            ]
            # Inference profile IDs are invokable model identifiers too and are
            # required for some cross-region / on-demand Bedrock models.
            try:
                profiles = client.list_inference_profiles(typeEquals="SYSTEM_DEFINED")
                for item in profiles.get("inferenceProfileSummaries", [])[:CATALOG_LIMIT]:
                    profile_id = item.get("inferenceProfileId")
                    if profile_id and all(model["id"] != profile_id for model in models):
                        models.append(
                            {
                                "id": profile_id,
                                "name": item.get("inferenceProfileName") or profile_id,
                                "free": None,
                                "context_length": None,
                            }
                        )
            except (BotoCoreError, ClientError):
                # Foundation models remain available even if optional profile
                # listing is unavailable for this IAM principal.
                return models[:CATALOG_LIMIT]
            return models[:CATALOG_LIMIT]

        try:
            import asyncio

            return await asyncio.wait_for(asyncio.to_thread(list_bedrock_models), timeout=8.0)
        except TimeoutError as exc:
            raise ProviderConnectionError(provider, timed_out=True) from exc
        except Exception as exc:
            status_code = (
                getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
            )
            if status_code:
                raise ProviderHTTPError(provider, int(status_code)) from exc
            raise ProviderConnectionError(provider, timed_out=False) from exc

    if spec.kind == "anthropic":
        if not api_key:
            raise ProviderHTTPError(provider, 401)
        items: list[dict[str, Any]] = []
        try:
            async with anthropic_factory(api_key, 8.0) as client:
                async for model in client.models.list(lifecycle=["active"]):
                    items.append(
                        {
                            "id": model.id,
                            "name": model.display_name or model.id,
                            "free": False,
                            "context_length": getattr(model, "max_input_tokens", None),
                        }
                    )
                    if len(items) >= CATALOG_LIMIT:
                        break
        except anthropic.APIError as exc:
            raise _translate_anthropic_error(exc) from exc
        return items

    if spec.kind == "ollama":
        if not base_url:
            raise ProviderHTTPError(provider, 404)
        url, headers = f"{base_url}/api/tags", {}
    else:
        if not api_key:
            raise ProviderHTTPError(provider, 401)
        catalog_base_url = base_url if provider == "freellmapi" else spec.base_url
        if not catalog_base_url:
            raise ProviderHTTPError(provider, 404)
        url, headers = (
            f"{catalog_base_url.rstrip('/')}/models",
            {"Authorization": f"Bearer {api_key}"},
        )

    try:
        async with httpx.AsyncClient(
            timeout=CATALOG_TIMEOUT, follow_redirects=False, transport=transport
        ) as client:
            response = await client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderConnectionError(provider, timed_out=True) from exc
    except httpx.HTTPError as exc:
        raise ProviderConnectionError(provider, timed_out=False) from exc
    if response.is_error:
        raise ProviderHTTPError(provider, response.status_code)
    if len(response.content) > MAX_CATALOG_BYTES:
        raise ValueError("Provider model catalog exceeded the response size limit.")
    payload = response.json()

    if spec.kind == "ollama":
        raw = payload.get("models", []) if isinstance(payload, dict) else []
        return [
            {"id": str(m["name"]), "name": str(m["name"]), "free": None, "context_length": None}
            for m in raw[:CATALOG_LIMIT]
            if isinstance(m, dict) and m.get("name")
        ]

    # OpenAI-style {"data": [...]}; Together returns a bare list.
    raw = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(raw, list):
        raise TypeError("Provider returned an invalid model catalog.")
    catalog: list[dict[str, Any]] = []
    for item in raw[:CATALOG_LIMIT]:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        model_id = str(item["id"])
        if provider == "gemini":
            model_id = model_id.removeprefix("models/")
        free = item.get("free") if isinstance(item.get("free"), bool) else None
        if free is None and isinstance(item.get("is_free"), bool):
            free = item["is_free"]
        pricing = item.get("pricing")
        if isinstance(pricing, dict) and "prompt" in pricing and "completion" in pricing:
            free = _safe_float(pricing["prompt"]) == 0 and _safe_float(pricing["completion"]) == 0
        context = item.get("context_length") or item.get("context_window")
        catalog.append(
            {
                "id": model_id,
                "name": str(item.get("name") or item.get("display_name") or model_id),
                "free": free,
                "context_length": context if isinstance(context, int) else None,
            }
        )
    return catalog
