"""Provider-neutral repository contracts.

Business workflows depend on these domain-shaped operations rather than GitHub
REST response dictionaries. GitHub is the first adapter; future providers implement
the same protocol without changing queue, agent or policy code.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class RepositoryProvider(Protocol):
    provider_name: str

    async def get_repository(self, full_name: str) -> Mapping[str, Any]: ...

    async def get_issue(self, full_name: str, number: int) -> Mapping[str, Any]: ...

    async def get_workflow_run(self, full_name: str, run_id: int) -> Mapping[str, Any]: ...

    async def list_pull_request_checks(
        self, full_name: str, head_sha: str
    ) -> list[Mapping[str, Any]]: ...

    async def create_pull_request(
        self, full_name: str, *, title: str, body: str, head: str, base: str
    ) -> Mapping[str, Any]: ...


class GitHubRepositoryProvider:
    """Thin domain adapter around the existing authenticated GitHub client."""

    provider_name = "github"

    def __init__(self, client: Any) -> None:
        self._client = client

    async def get_repository(self, full_name: str) -> Mapping[str, Any]:
        owner, repo = _split_repository(full_name)
        result = await self._client.get_repository(owner, repo)
        return {
            "provider": self.provider_name,
            "full_name": result.get("full_name") or full_name,
            "default_branch": result.get("default_branch"),
            "private": bool(result.get("private")),
            "archived": bool(result.get("archived")),
            "html_url": result.get("html_url"),
        }

    async def get_issue(self, full_name: str, number: int) -> Mapping[str, Any]:
        owner, repo = _split_repository(full_name)
        result = await self._client.get_issue(owner, repo, number)
        return {
            "number": result.get("number"),
            "title": result.get("title"),
            "body": result.get("body"),
            "state": result.get("state"),
            "labels": result.get("labels") or [],
            "html_url": result.get("html_url"),
            "is_pull_request": bool(result.get("pull_request")),
        }

    async def get_workflow_run(self, full_name: str, run_id: int) -> Mapping[str, Any]:
        owner, repo = _split_repository(full_name)
        result = await self._client._request_json(
            "GET", f"/repos/{owner}/{repo}/actions/runs/{run_id}"
        )
        return {
            "id": result.get("id"),
            "head_sha": result.get("head_sha"),
            "head_branch": result.get("head_branch"),
            "status": result.get("status"),
            "conclusion": result.get("conclusion"),
            "html_url": result.get("html_url"),
        }

    async def list_pull_request_checks(
        self, full_name: str, head_sha: str
    ) -> list[Mapping[str, Any]]:
        owner, repo = _split_repository(full_name)
        result = await self._client._request_json(
            "GET", f"/repos/{owner}/{repo}/commits/{head_sha}/check-runs"
        )
        return [
            {
                "name": item.get("name"),
                "status": item.get("status"),
                "conclusion": item.get("conclusion"),
            }
            for item in result.get("check_runs", [])
            if isinstance(item, dict)
        ]

    async def create_pull_request(
        self, full_name: str, *, title: str, body: str, head: str, base: str
    ) -> Mapping[str, Any]:
        owner, repo = _split_repository(full_name)
        result = await self._client.create_pull_request(
            owner, repo, title=title, body=body, head=head, base=base
        )
        return {
            "number": result.get("number"),
            "html_url": result.get("html_url"),
            "state": result.get("state"),
            "draft": result.get("draft"),
        }


def _split_repository(full_name: str) -> tuple[str, str]:
    parts = full_name.split("/")
    if len(parts) != 2 or not all(parts) or any(part in {".", ".."} for part in parts):
        raise ValueError("Repository must be an owner/name pair.")
    if any(ord(char) < 33 for char in full_name):
        raise ValueError("Repository name contains invalid characters.")
    return parts[0], parts[1]
