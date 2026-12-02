"""Stage 5 disposable sandbox lifecycle manager & runner HTTP control-plane client.

Talks strictly to an isolated remote sandbox runner (`SANDBOX_RUNNER_URL`).
Never runs containers, Docker sockets, or repository commands on the API host.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.coding_agent import SandboxUnavailableError
from app.config import SandboxSettings
from app.models import ContributionTask, SandboxWorkspace
from app.task_planner import is_policy_safe_command

DEFAULT_SANDBOX_LIMITS = {
    "runtime": "runsc",
    "non_root_uid": 65532,
    "read_only_root": True,
    "cap_drop_all": True,
    "network_egress": "none",
    "cpus": "1.0",
    "memory": "512m",
    "pids_limit": 64,
    "wall_timeout_seconds": 300,
}


def _workspace_owned_by(owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    if owner_id is None:
        return SandboxWorkspace.user_id.is_(None)
    return SandboxWorkspace.user_id == owner_id


class SandboxRunnerClient:
    """HTTP control-plane client for isolated Stage 5 sandbox workers."""

    def __init__(
        self,
        settings: SandboxSettings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not settings.runner_url:
            raise SandboxUnavailableError(
                "Isolated sandbox runner is not configured (SANDBOX_RUNNER_URL). "
                "Untrusted repository validation cannot run on the API host."
            )
        self._base_url = settings.runner_url.rstrip("/")
        self._token = settings.runner_token
        self._timeout = settings.runner_timeout_seconds
        self._http_client = http_client

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        if self._http_client is not None:
            response = await self._http_client.request(
                method, url, headers=self._headers(), **kwargs
            )
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.request(method, url, headers=self._headers(), **kwargs)
        if response.status_code >= 500:
            raise SandboxUnavailableError(f"Sandbox runner returned {response.status_code}.")
        response.raise_for_status()
        return dict(response.json())

    async def create_workspace(
        self,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        repository_full_name: str,
        pinned_commit_sha: str,
        diff_text: str,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/api/v1/sandbox/workspaces",
            json={
                "workspace_id": str(workspace_id),
                "task_id": str(task_id),
                "repository_full_name": repository_full_name,
                "pinned_commit_sha": pinned_commit_sha,
                "diff_text": diff_text,
                "limits": DEFAULT_SANDBOX_LIMITS,
            },
        )

    async def run_validation_commands(
        self,
        workspace_id: uuid.UUID,
        *,
        commands: list[str],
    ) -> dict[str, Any]:
        safe = [cmd for cmd in commands if is_policy_safe_command(cmd)]
        return await self._request(
            "POST",
            f"/api/v1/sandbox/workspaces/{workspace_id}/validate",
            json={"commands": safe},
        )

    async def destroy_workspace(self, workspace_id: uuid.UUID) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/api/v1/sandbox/workspaces/{workspace_id}/destroy",
            json={},
        )


def create_workspace_record(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
) -> SandboxWorkspace:
    workspace = SandboxWorkspace(
        task_id=task.id,
        user_id=owner_id,
        repository_full_name=task.repository_full_name,
        pinned_commit_sha=task.pinned_commit_sha,
        runtime_profile=DEFAULT_SANDBOX_LIMITS["runtime"],
        status="running",
        cleanup_status="pending",
        limits=dict(DEFAULT_SANDBOX_LIMITS),
        started_at=datetime.now(UTC),
    )
    session.add(workspace)
    session.flush()
    return workspace


def finalize_workspace_record(
    session: Session,
    workspace: SandboxWorkspace,
    *,
    status: str,
    cleanup_verified: bool,
    exit_code: int | None,
    resource_usage: dict[str, Any],
    logs_excerpt: str,
) -> SandboxWorkspace:
    workspace.status = status
    workspace.cleanup_status = "cleaned" if cleanup_verified else "cleanup_failed"
    workspace.exit_code = exit_code
    workspace.resource_usage = resource_usage
    workspace.logs_excerpt = logs_excerpt[:8000]
    workspace.destroyed_at = datetime.now(UTC)
    session.commit()
    session.refresh(workspace)
    return workspace


def list_workspaces(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
    task_id: uuid.UUID | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[int, list[SandboxWorkspace]]:
    filters = [_workspace_owned_by(owner_id)]
    if task_id is not None:
        filters.append(SandboxWorkspace.task_id == task_id)
    total = session.scalar(select(func.count()).select_from(SandboxWorkspace).where(*filters))
    stmt = (
        select(SandboxWorkspace)
        .where(*filters)
        .order_by(SandboxWorkspace.created_at.desc(), SandboxWorkspace.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    return int(total or 0), list(session.scalars(stmt))


def get_workspace(
    session: Session,
    workspace_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> SandboxWorkspace | None:
    stmt = select(SandboxWorkspace).where(
        SandboxWorkspace.id == workspace_id,
        _workspace_owned_by(owner_id),
    )
    return session.scalars(stmt).one_or_none()
