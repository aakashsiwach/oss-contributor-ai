"""Provider-neutral sandbox abstraction & Vercel Sandbox HTTP adapter client."""

from __future__ import annotations

import asyncio
import logging
import shlex
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import SandboxSettings
from app.sandbox_http import SandboxHttpClient, SandboxUnavailableError
from app.sandbox_install import (
    DEPENDENCY_FILES,
    DependencyInstallError,
    needs_install,
    plan_install,
    python_module_command,
)
from app.task_planner import is_policy_safe_command

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SandboxCreateResult:
    provider: str
    sandbox_ref: str
    status: str
    telemetry: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SandboxExecutionStatus:
    cmd_id: str
    status: str  # "running" | "completed" | "failed" | "cancelled"
    exit_code: int | None
    duration_ms: int
    stdout: str = ""
    stderr: str = ""
    truncated: bool = False
    telemetry: dict[str, Any] = field(default_factory=dict)


class SandboxProvider(Protocol):
    """Provider-neutral isolated sandbox lifecycle & command execution interface."""

    name: str

    async def check_health(self) -> dict[str, Any]: ...

    async def create_sandbox(
        self,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        repository_full_name: str,
        pinned_commit_sha: str,
        diff_text: str,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> SandboxCreateResult: ...

    async def execute_validation(
        self,
        *,
        workspace_id: uuid.UUID,
        sandbox_ref: str,
        commands: list[str],
    ) -> dict[str, Any]: ...

    async def upload_files(
        self,
        sandbox_ref: str,
        files: list[dict[str, Any]],
    ) -> dict[str, Any]: ...

    async def download_files(
        self,
        sandbox_ref: str,
        paths: list[str],
    ) -> dict[str, Any]: ...

    async def get_execution_status(
        self,
        sandbox_ref: str,
        cmd_id: str,
    ) -> SandboxExecutionStatus: ...

    async def cancel_execution(
        self,
        sandbox_ref: str,
        cmd_id: str,
        *,
        signal: str = "SIGTERM",
    ) -> dict[str, Any]: ...

    async def stop_sandbox(self, sandbox_ref: str) -> dict[str, Any]: ...

    async def destroy_sandbox(
        self, workspace_id: uuid.UUID, sandbox_ref: str
    ) -> dict[str, Any]: ...


PATCH_FILENAME = ".oss-contributor-patch.diff"


def _vercel_base_path(runner_url: str) -> tuple[str, str]:
    """Normalize root URL and prefix so either origin or .../vercel-sandbox works."""
    cleaned = runner_url.rstrip("/")
    if cleaned.endswith("/vercel-sandbox"):
        return cleaned[: -len("/vercel-sandbox")], "/vercel-sandbox"
    return cleaned, "/vercel-sandbox"


def _telemetry_to_resource_usage(telemetry: dict[str, Any], wall_seconds: int) -> dict[str, Any]:
    return {
        "cpu_ms": int(
            telemetry.get("activeCpuUsageMs") or telemetry.get("totalActiveCpuDurationMs") or 0
        ),
        "peak_memory_mb": int(telemetry.get("memoryMb") or 0),
        "disk_mb": 0,
        "wall_seconds": max(0, int(wall_seconds)),
    }


class VercelSandboxProvider:
    """Adapter talking to the Next.js Vercel Sandbox Node control plane (/vercel-sandbox/*)."""

    name = "vercel"

    def __init__(
        self,
        settings: SandboxSettings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not settings.runner_url:
            raise SandboxUnavailableError(
                "Isolated sandbox runner is not configured (SANDBOX_RUNNER_URL). "
                "Untrusted repository execution cannot run on the API host."
            )
        base_url, prefix = _vercel_base_path(settings.runner_url)
        self._prefix = prefix
        self._settings = settings
        self._client = SandboxHttpClient(
            runner_url=base_url,
            runner_token=settings.runner_token,
            timeout_seconds=settings.runner_timeout_seconds,
            http_client=http_client,
        )

    async def check_health(self) -> dict[str, Any]:
        return await self._client.request("GET", f"{self._prefix}/health")

    async def create_sandbox(
        self,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        repository_full_name: str,
        pinned_commit_sha: str,
        diff_text: str,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> SandboxCreateResult:
        files = []
        if diff_text.strip():
            # Stored patches are stripped, and git rejects one without a final newline.
            content = diff_text if diff_text.endswith("\n") else f"{diff_text}\n"
            files.append({"path": PATCH_FILENAME, "content": content})
        for artifact in artifacts or []:
            files.append(
                {
                    "path": str(artifact["path"]),
                    "contentBase64": str(artifact["content_base64"]),
                    "sha256": str(artifact["sha256"]),
                }
            )
        sandbox_ref = f"oss-{workspace_id.hex[:20]}"
        try:
            out = await self._client.request(
                "POST",
                f"{self._prefix}/sandboxes",
                json={
                    "name": sandbox_ref,
                    "image": self._settings.vercel_image,
                    "timeoutMs": self._settings.max_session_timeout_seconds * 1000,
                    "vcpus": 1,
                    "networkMode": "deny-all",
                    "source": {
                        "type": "git",
                        "url": f"https://github.com/{repository_full_name}.git",
                        "revision": pinned_commit_sha,
                        "depth": 1,
                    },
                    "files": files,
                },
            )
        except Exception:
            # The control-plane request may time out after Vercel created the sandbox
            # but before the API received its name. Reconcile by the deterministic name.
            try:
                cleanup = await asyncio.shield(self.stop_sandbox(sandbox_ref))
                if cleanup.get("cleanup_verified") is not True:
                    logger.error(
                        "Sandbox provisioning failed and cleanup was not verified for %s.",
                        sandbox_ref,
                    )
            except Exception:
                logger.exception(
                    "Sandbox provisioning failed and orphan cleanup could not be verified for %s.",
                    sandbox_ref,
                )
            raise

        return SandboxCreateResult(
            provider=self.name,
            sandbox_ref=str(out.get("sandboxName") or sandbox_ref),
            status=str(out.get("status", "running")),
            telemetry=dict(out.get("telemetry") or {}),
        )

    async def _poll_until_finished(
        self,
        sandbox_ref: str,
        cmd_id: str,
        timeout_seconds: float,
    ) -> SandboxExecutionStatus:
        deadline = time.monotonic() + timeout_seconds
        while True:
            status = await self.get_execution_status(sandbox_ref, cmd_id)
            if status.status != "running":
                return status
            if time.monotonic() >= deadline:
                await self.cancel_execution(sandbox_ref, cmd_id, signal="SIGTERM")
                return SandboxExecutionStatus(
                    cmd_id=cmd_id,
                    status="failed",
                    exit_code=124,
                    duration_ms=int(timeout_seconds * 1000),
                    stderr="Command exceeded sandbox polling timeout and was cancelled.",
                    telemetry=status.telemetry,
                )
            await asyncio.sleep(min(self._settings.poll_interval_seconds, 2.0))

    async def install_dependencies(self, sandbox_ref: str, commands: list[str]) -> None:
        """Install what the checks need, with network access to package registries only.

        Every later command is started with ``deny-all``, which closes that access first.
        """
        safe_commands = [cmd for cmd in commands if is_policy_safe_command(cmd)]
        if not needs_install(safe_commands):
            return
        read = await self.download_files(sandbox_ref, list(DEPENDENCY_FILES))
        files = {
            path: str(entry["content"])
            for path, entry in (read.get("files") or {}).items()
            if entry.get("content") is not None
        }
        timeout = self._settings.install_timeout_seconds
        started = time.monotonic()
        for parts in plan_install(safe_commands, files):
            launch = await self._client.request(
                "POST",
                f"{self._prefix}/sandboxes/{sandbox_ref}/commands",
                json={
                    "cmd": parts[0],
                    "args": parts[1:],
                    "networkMode": "registries",
                    "timeoutMs": timeout * 1000,
                },
            )
            finished = await self._poll_until_finished(sandbox_ref, str(launch["cmdId"]), timeout)
            if finished.exit_code == 0:
                continue
            command = shlex.join(parts)
            output = "\n".join(p for p in [finished.stdout, finished.stderr] if p).strip()
            raise DependencyInstallError(
                f"Dependencies could not be installed, so the patch was not tested: "
                f"'{command}' failed (exit code {finished.exit_code}).",
                {
                    "resource_usage": _telemetry_to_resource_usage(
                        finished.telemetry, round(time.monotonic() - started)
                    ),
                    # Installers report the cause last.
                    "logs_excerpt": f"$ {command}\n{output[-7000:]}",
                },
            )

    async def execute_validation(
        self,
        *,
        workspace_id: uuid.UUID,
        sandbox_ref: str,
        commands: list[str],
    ) -> dict[str, Any]:
        del workspace_id
        checks: list[dict[str, Any]] = []
        latest_telemetry: dict[str, Any] = {}
        logs_parts: list[str] = []
        started = time.monotonic()

        safe_commands = [cmd for cmd in commands if is_policy_safe_command(cmd)]
        for raw_cmd in safe_commands:
            parts = shlex.split(raw_cmd)
            if not parts:
                continue
            parts = python_module_command(parts)
            launch = await self._client.request(
                "POST",
                f"{self._prefix}/sandboxes/{sandbox_ref}/commands",
                json={
                    "cmd": parts[0],
                    "args": parts[1:],
                    "networkMode": "deny-all",
                    "timeoutMs": self._settings.max_session_timeout_seconds * 1000,
                },
            )
            cmd_id = str(launch["cmdId"])
            finished = await self._poll_until_finished(
                sandbox_ref, cmd_id, self._settings.max_poll_seconds
            )
            latest_telemetry = finished.telemetry or latest_telemetry
            passed = finished.exit_code == 0
            combined = "\n".join(p for p in [finished.stdout, finished.stderr] if p).strip()
            if combined:
                logs_parts.append(f"$ {raw_cmd}\n{combined[:2000]}")
            checks.append(
                {
                    "command": raw_cmd,
                    "category": "test",
                    "status": "passed" if passed else "failed",
                    "exit_code": finished.exit_code,
                    "duration_ms": finished.duration_ms,
                    "passed_count": 1 if passed else 0,
                    "failed_count": 0 if passed else 1,
                    "skipped_count": 0,
                    "tool_version": "vercel-sandbox",
                    "output_excerpt": combined[:1000],
                }
            )

        wall_seconds = int(max(0, round(time.monotonic() - started)))
        return {
            "checks": checks,
            "resource_usage": _telemetry_to_resource_usage(latest_telemetry, wall_seconds),
            "telemetry": latest_telemetry,
            "logs_excerpt": "\n\n".join(logs_parts)[:8000],
        }

    async def upload_files(
        self,
        sandbox_ref: str,
        files: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return await self._client.request(
            "POST",
            f"{self._prefix}/sandboxes/{sandbox_ref}/files",
            json={"write": files},
        )

    async def download_files(
        self,
        sandbox_ref: str,
        paths: list[str],
    ) -> dict[str, Any]:
        return await self._client.request(
            "POST",
            f"{self._prefix}/sandboxes/{sandbox_ref}/files",
            json={"read": paths},
        )

    async def get_execution_status(
        self,
        sandbox_ref: str,
        cmd_id: str,
    ) -> SandboxExecutionStatus:
        out = await self._client.request(
            "GET",
            f"{self._prefix}/sandboxes/{sandbox_ref}/commands/{cmd_id}",
        )
        return SandboxExecutionStatus(
            cmd_id=str(out.get("cmdId") or cmd_id),
            status=str(out.get("status", "running")),
            exit_code=out.get("exitCode"),
            duration_ms=int(out.get("durationMs") or 0),
            stdout=str(out.get("stdout") or ""),
            stderr=str(out.get("stderr") or ""),
            truncated=bool(out.get("truncated", False)),
            telemetry=dict(out.get("telemetry") or {}),
        )

    async def cancel_execution(
        self,
        sandbox_ref: str,
        cmd_id: str,
        *,
        signal: str = "SIGTERM",
    ) -> dict[str, Any]:
        return await self._client.request(
            "POST",
            f"{self._prefix}/sandboxes/{sandbox_ref}/commands/{cmd_id}",
            json={"signal": signal},
        )

    async def stop_sandbox(self, sandbox_ref: str) -> dict[str, Any]:
        out = await self._client.request(
            "POST",
            f"{self._prefix}/sandboxes/{sandbox_ref}/stop",
            json={},
        )
        return {
            "cleanup_verified": bool(out.get("cleanupVerified", True)),
            "telemetry": dict(out.get("telemetry") or {}),
        }

    async def destroy_sandbox(self, workspace_id: uuid.UUID, sandbox_ref: str) -> dict[str, Any]:
        del workspace_id
        return await self.stop_sandbox(sandbox_ref)


class LegacySandboxProvider:
    """Adapter preserving the original /api/v1/sandbox/workspaces HTTP contract."""

    name = "legacy"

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
        self._client = SandboxHttpClient(
            runner_url=settings.runner_url,
            runner_token=settings.runner_token,
            timeout_seconds=settings.runner_timeout_seconds,
            http_client=http_client,
        )

    async def check_health(self) -> dict[str, Any]:
        return await self._client.request("GET", "/health")

    async def create_sandbox(
        self,
        *,
        workspace_id: uuid.UUID,
        task_id: uuid.UUID,
        repository_full_name: str,
        pinned_commit_sha: str,
        diff_text: str,
        artifacts: list[dict[str, Any]] | None = None,
    ) -> SandboxCreateResult:
        if artifacts:
            raise SandboxUnavailableError(
                "The legacy sandbox does not support verified binary patch artifacts; configure the Vercel Sandbox provider."
            )
        out = await self._client.request(
            "POST",
            "/api/v1/sandbox/workspaces",
            json={
                "workspace_id": str(workspace_id),
                "task_id": str(task_id),
                "repository_full_name": repository_full_name,
                "pinned_commit_sha": pinned_commit_sha,
                "diff_text": diff_text,
                "limits": {
                    "runtime": "runsc",
                    "non_root_uid": 65532,
                    "read_only_root": True,
                    "cap_drop_all": True,
                    "network_egress": "none",
                    "cpus": "1.0",
                    "memory": "512m",
                    "pids_limit": 64,
                    "wall_timeout_seconds": 300,
                },
            },
        )
        return SandboxCreateResult(
            provider=self.name,
            sandbox_ref=str(workspace_id),
            status=str(out.get("status", "ready")),
        )

    async def execute_validation(
        self,
        *,
        workspace_id: uuid.UUID,
        sandbox_ref: str,
        commands: list[str],
    ) -> dict[str, Any]:
        del sandbox_ref
        safe = [cmd for cmd in commands if is_policy_safe_command(cmd)]
        return await self._client.request(
            "POST",
            f"/api/v1/sandbox/workspaces/{workspace_id}/validate",
            json={"commands": safe},
        )

    async def upload_files(self, sandbox_ref: str, files: list[dict[str, Any]]) -> dict[str, Any]:
        raise SandboxUnavailableError(
            f"Direct file upload not supported on legacy sandbox '{sandbox_ref}'."
        )

    async def download_files(self, sandbox_ref: str, paths: list[str]) -> dict[str, Any]:
        raise SandboxUnavailableError(
            f"Direct file download not supported on legacy sandbox '{sandbox_ref}'."
        )

    async def get_execution_status(self, sandbox_ref: str, cmd_id: str) -> SandboxExecutionStatus:
        raise SandboxUnavailableError(
            f"Async command status not supported on legacy sandbox '{sandbox_ref}/{cmd_id}'."
        )

    async def cancel_execution(
        self, sandbox_ref: str, cmd_id: str, *, signal: str = "SIGTERM"
    ) -> dict[str, Any]:
        del sandbox_ref, cmd_id, signal
        return {"status": "cancelled"}

    async def stop_sandbox(self, sandbox_ref: str) -> dict[str, Any]:
        return await self._client.request(
            "POST",
            f"/api/v1/sandbox/workspaces/{sandbox_ref}/destroy",
            json={},
        )

    async def destroy_sandbox(self, workspace_id: uuid.UUID, sandbox_ref: str) -> dict[str, Any]:
        del sandbox_ref
        return await self._client.request(
            "POST",
            f"/api/v1/sandbox/workspaces/{workspace_id}/destroy",
            json={},
        )


def select_sandbox_provider(
    settings: SandboxSettings,
    *,
    http_client: httpx.AsyncClient | None = None,
) -> SandboxProvider:
    if settings.effective_provider == "vercel":
        return VercelSandboxProvider(settings, http_client=http_client)
    return LegacySandboxProvider(settings, http_client=http_client)
