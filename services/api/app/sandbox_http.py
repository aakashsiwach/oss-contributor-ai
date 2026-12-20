"""Shared HTTP control-plane transport for Stage 4/5 isolated sandbox runners."""

from typing import Any

import httpx


class SandboxUnavailableError(Exception):
    """Fail closed when no isolated sandbox runner is configured or reachable."""

    def __init__(self, message: str, *, code: str = "SANDBOX_UNAVAILABLE") -> None:
        super().__init__(message)
        self.code = code


class SandboxHttpClient:
    """Thin authenticated JSON client targeting ``SANDBOX_RUNNER_URL``."""

    def __init__(
        self,
        *,
        runner_url: str,
        runner_token: str | None,
        timeout_seconds: float,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._runner_url = runner_url.rstrip("/")
        self._runner_token = runner_token
        self._timeout = timeout_seconds
        self._http_client = http_client

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._runner_token:
            headers["Authorization"] = f"Bearer {self._runner_token}"
        return headers

    async def request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self._runner_url}{path}"
        try:
            if self._http_client is not None:
                response = await self._http_client.request(
                    method,
                    url,
                    headers=self._headers(),
                    timeout=self._timeout,
                    **kwargs,
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.request(method, url, headers=self._headers(), **kwargs)
        except httpx.TimeoutException as exc:
            raise SandboxUnavailableError(
                "Isolated sandbox runner request timed out.", code="SANDBOX_TIMEOUT"
            ) from exc
        except httpx.RequestError as exc:
            raise SandboxUnavailableError(
                "Unable to reach the isolated sandbox runner.", code="SANDBOX_UNREACHABLE"
            ) from exc

        if response.status_code in {401, 403}:
            raise SandboxUnavailableError(
                "Isolated sandbox runner rejected its configured token.",
                code="SANDBOX_AUTH_REJECTED",
            )
        if response.status_code == 404:
            raise SandboxUnavailableError(
                "Isolated sandbox runner health or API route was not found.",
                code="SANDBOX_ENDPOINT_NOT_FOUND",
            )
        if response.status_code == 503:
            try:
                error_payload = response.json()
            except ValueError:
                error_payload = {}
            error_detail = error_payload.get("detail") if isinstance(error_payload, dict) else None
            if isinstance(error_detail, str):
                detail_lower = error_detail.lower()
                if "sandbox_runner_token" in detail_lower:
                    raise SandboxUnavailableError(
                        "Sandbox runner is missing its control-plane token.",
                        code="SANDBOX_RUNNER_TOKEN_MISSING",
                    )
                if "vercel sandbox credentials missing" in detail_lower or (
                    "sandbox" in detail_lower
                    and "credentials" in detail_lower
                    and "missing" in detail_lower
                ):
                    raise SandboxUnavailableError(
                        "Vercel Sandbox provider credentials are not configured.",
                        code="SANDBOX_PROVIDER_CREDENTIALS_MISSING",
                    )
        if response.status_code >= 500:
            raise SandboxUnavailableError(
                f"Isolated sandbox runner error ({response.status_code}).",
                code="SANDBOX_UPSTREAM_ERROR",
            )
        if response.status_code >= 400:
            raise SandboxUnavailableError(
                f"Isolated sandbox runner rejected the request ({response.status_code}).",
                code="SANDBOX_REQUEST_REJECTED",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise SandboxUnavailableError("Isolated sandbox runner returned invalid JSON.") from exc
        if not isinstance(payload, dict):
            raise SandboxUnavailableError(
                "Isolated sandbox runner returned an unexpected response."
            )
        return payload
