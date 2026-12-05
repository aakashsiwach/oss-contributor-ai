"""Regression coverage for orphaned Vercel sandbox recovery."""

import asyncio
import uuid

import httpx
import pytest

from app.config import SandboxSettings
from app.sandbox_http import SandboxUnavailableError
from app.sandbox_provider import VercelSandboxProvider


def test_vercel_sandbox_provision_timeout_reconciles_by_deterministic_name() -> None:
    requests: list[str] = []

    def dispatch(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/vercel-sandbox/sandboxes":
            raise httpx.ReadTimeout("response timed out after remote create", request=request)
        if request.url.path == "/vercel-sandbox/sandboxes/oss-1234567890abcdef1234/stop":
            return httpx.Response(200, json={"cleanupVerified": True})
        return httpx.Response(404, json={"detail": "not found"})

    async def run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(dispatch)) as client:
            provider = VercelSandboxProvider(
                SandboxSettings(
                    runner_url="https://runner.example",
                    runner_token="runner-secret",
                ),
                http_client=client,
            )
            workspace_id = uuid.UUID("12345678-90ab-cdef-1234-567890abcdef")
            with pytest.raises(SandboxUnavailableError, match="timed out"):
                await provider.create_sandbox(
                    workspace_id=workspace_id,
                    task_id=uuid.uuid4(),
                    repository_full_name="example/demo",
                    pinned_commit_sha="a" * 40,
                    diff_text="",
                )

    asyncio.run(run())
    assert requests == [
        "/vercel-sandbox/sandboxes",
        "/vercel-sandbox/sandboxes/oss-1234567890abcdef1234/stop",
    ]
