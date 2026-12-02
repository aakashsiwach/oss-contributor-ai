"""Shared HTTP control-plane transport for Stage 4/5 isolated sandbox runners."""

from typing import Any

import httpx


class SandboxUnavailableError(Exception):
    """Fail closed when no isolated sandbox runner is configured or reachable."""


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
        if self._http_client is not None:
            response = await self._http_client.request(
                method, url, headers=self._headers(), **kwargs
            )
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.request(method, url, headers=self._headers(), **kwargs)
        if response.status_code >= 500:
            raise SandboxUnavailableError(
                f"Isolated sandbox runner error ({response.status_code})."
            )
        response.raise_for_status()
        return dict(response.json())
