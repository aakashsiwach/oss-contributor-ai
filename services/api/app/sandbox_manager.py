"""Stage 5 disposable sandbox lifecycle manager & runner HTTP control-plane client.

Talks strictly to an isolated remote sandbox runner (`SANDBOX_RUNNER_URL`).
Never runs containers, Docker sockets, or repository commands on the API host.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.auth import owned_by
from app.config import SandboxSettings
from app.models import ContributionTask, SandboxWorkspace
from app.sandbox_http import SandboxUnavailableError
from app.sandbox_provider import (
    PATCH_FILENAME,
    LegacySandboxProvider,
    VercelSandboxProvider,
    select_sandbox_provider,
)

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


class SandboxRunnerClient:
    """HTTP control-plane facade for isolated Stage 5 sandbox workers."""

    def __init__(
        self,
        settings: SandboxSettings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._provider = select_sandbox_provider(settings, http_client=http_client)
        self.provider_name = self._provider.name

    async def create_workspace(
        self,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        repository_full_name: str,
        pinned_commit_sha: str,
        diff_text: str,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        res = await self._provider.create_sandbox(
            workspace_id=workspace_id,
            task_id=task_id,
            repository_full_name=repository_full_name,
            pinned_commit_sha=pinned_commit_sha,
            diff_text=diff_text,
            artifacts=artifacts,
        )
        return {
            "provider": res.provider,
            "sandbox_ref": res.sandbox_ref,
            "status": res.status,
            "telemetry": res.telemetry,
        }

    async def run_validation_commands(
        self,
        workspace_id: uuid.UUID,
        *,
        commands: list[str],
        sandbox_ref: str | None = None,
        apply_patch: bool = True,
    ) -> dict[str, Any]:
        ref = sandbox_ref or str(workspace_id)
        if isinstance(self._provider, VercelSandboxProvider):
            # Install before the patch exists in the tree, so model-written manifests never
            # choose what is downloaded while the network is open.
            await self._provider.install_dependencies(ref, commands)
            # The sandbox starts from a clean clone with the patch only uploaded beside it.
            # Apply it first, or the checks would pass or fail on the unpatched code.
            if apply_patch:
                applied = await self._provider.execute_validation(
                    workspace_id=workspace_id,
                    sandbox_ref=ref,
                    commands=[f"git apply {PATCH_FILENAME}"],
                )
                checks = applied.get("checks") or []
                if not checks:
                    raise SandboxUnavailableError("The patch could not be applied in the sandbox.")
                if checks[0].get("exit_code") != 0:
                    return applied
        return await self._provider.execute_validation(
            workspace_id=workspace_id,
            sandbox_ref=ref,
            commands=commands,
        )

    async def destroy_workspace(
        self,
        workspace_id: uuid.UUID,
        *,
        sandbox_ref: str | None = None,
    ) -> dict[str, Any]:
        if isinstance(self._provider, LegacySandboxProvider):
            return await self._provider.destroy_sandbox(workspace_id, str(workspace_id))
        return await self._provider.destroy_sandbox(
            workspace_id, sandbox_ref or f"oss-{workspace_id.hex[:20]}"
        )


def create_workspace_record(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    runtime_profile: str | None = None,
) -> SandboxWorkspace:
    workspace = SandboxWorkspace(
        task_id=task.id,
        user_id=owner_id,
        repository_full_name=task.repository_full_name,
        pinned_commit_sha=task.pinned_commit_sha,
        runtime_profile=runtime_profile or str(DEFAULT_SANDBOX_LIMITS["runtime"]),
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
    filters = [owned_by(SandboxWorkspace, owner_id)]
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
        owned_by(SandboxWorkspace, owner_id),
    )
    return session.scalars(stmt).one_or_none()


def reconcile_stale_workspaces(session: Session, *, max_age_seconds: int = 2400) -> int:
    """Recover orphaned running workspaces past TTL so crashes do not wedge concurrency quotas."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(seconds=max(60, int(max_age_seconds)))
    stmt = (
        update(SandboxWorkspace)
        .where(
            SandboxWorkspace.status == "running",
            SandboxWorkspace.started_at.is_not(None),
            SandboxWorkspace.started_at < cutoff,
        )
        .values(
            status="failed",
            cleanup_status="cleanup_unknown",
            destroyed_at=now,
        )
    )
    updated = int(session.execute(stmt).rowcount or 0)
    if updated > 0:
        session.commit()
    return updated
