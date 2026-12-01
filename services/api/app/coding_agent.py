"""Stage 4.4-4.5 provider-neutral CodingAgent interface and bounded execution controls.

Per ADR-0006 and ADR-0007:
- Untrusted repository code never executes in the API process.
- Coding agents run strictly inside the isolated sandbox runner service.
- Neither the agent nor the sandbox receives GitHub tokens or platform secrets.
- Patches touching out-of-scope or protected files are rejected before storage/review.
"""

import hashlib
import hmac
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.config import SandboxSettings
from app.repo_inspector import is_safe_repo_path
from app.schemas import PatchMetadata
from app.task_planner import DEFAULT_PROTECTED_PATHS


class SandboxUnavailableError(Exception):
    """Fail closed when no isolated sandbox runner is configured or reachable."""


class ScopeViolationError(Exception):
    """Raised when an agent modifies files outside approved scope or protected paths."""


@dataclass(frozen=True)
class CodingAgentTaskInput:
    task_id: str
    repository_full_name: str
    pinned_commit_sha: str
    title: str
    problem_statement: str
    allowed_paths: list[str]
    protected_paths: list[str]
    validation_commands: list[str]
    max_tokens: int
    max_wall_seconds: int


@dataclass(frozen=True)
class AgentEvent:
    kind: str
    message: str
    timestamp: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentRunStatus:
    run_id: str
    provider: str
    status: str  # "queued" | "running" | "completed" | "failed" | "cancelled"
    used_tokens: int = 0
    used_seconds: int = 0
    used_cost_usd: float = 0.0
    error_detail: str | None = None


@dataclass(frozen=True)
class AgentPatchResult:
    run_id: str
    provider: str
    diff_text: str
    events: list[AgentEvent]
    used_tokens: int
    used_seconds: int
    used_cost_usd: float


class CodingAgent(Protocol):
    """Provider-neutral coding-agent contract (Section 4.4)."""

    name: str

    async def start_task(self, task: CodingAgentTaskInput) -> AgentRunStatus: ...

    async def get_status(self, run_id: str) -> AgentRunStatus: ...

    async def stream_events(self, run_id: str) -> AsyncIterator[AgentEvent]: ...

    async def cancel(self, run_id: str) -> AgentRunStatus: ...

    async def collect_result(self, run_id: str) -> AgentPatchResult: ...


class HttpSandboxCodingAgent:
    """Coding-agent adapter delegating exclusively to the isolated Stage 5 sandbox runner."""

    def __init__(
        self,
        *,
        name: str,
        runner_url: str,
        runner_token: str | None,
        timeout_seconds: float,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.name = name
        self._runner_url = runner_url.rstrip("/")
        self._runner_token = runner_token
        self._timeout = timeout_seconds
        self._http_client = http_client

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._runner_token:
            headers["Authorization"] = f"Bearer {self._runner_token}"
        return headers

    async def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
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

    async def start_task(self, task: CodingAgentTaskInput) -> AgentRunStatus:
        payload = {
            "agent": self.name,
            "task_id": task.task_id,
            "repository_full_name": task.repository_full_name,
            "pinned_commit_sha": task.pinned_commit_sha,
            "title": task.title,
            "problem_statement": task.problem_statement,
            "allowed_paths": task.allowed_paths,
            "protected_paths": task.protected_paths,
            "validation_commands": task.validation_commands,
            "max_tokens": task.max_tokens,
            "max_wall_seconds": task.max_wall_seconds,
        }
        data = await self._request("POST", "/api/v1/sandbox/agent-runs", json=payload)
        return AgentRunStatus(
            run_id=str(data["run_id"]),
            provider=self.name,
            status=str(data["status"]),
            used_tokens=int(data.get("used_tokens", 0)),
            used_seconds=int(data.get("used_seconds", 0)),
            used_cost_usd=float(data.get("used_cost_usd", 0.0)),
            error_detail=data.get("error_detail"),
        )

    async def get_status(self, run_id: str) -> AgentRunStatus:
        data = await self._request("GET", f"/api/v1/sandbox/agent-runs/{run_id}")
        return AgentRunStatus(
            run_id=str(data["run_id"]),
            provider=self.name,
            status=str(data["status"]),
            used_tokens=int(data.get("used_tokens", 0)),
            used_seconds=int(data.get("used_seconds", 0)),
            used_cost_usd=float(data.get("used_cost_usd", 0.0)),
            error_detail=data.get("error_detail"),
        )

    async def stream_events(self, run_id: str) -> AsyncIterator[AgentEvent]:
        data = await self._request("GET", f"/api/v1/sandbox/agent-runs/{run_id}/events")
        for item in data.get("events", []):
            yield AgentEvent(
                kind=str(item.get("kind", "log")),
                message=str(item.get("message", "")),
                timestamp=str(item.get("timestamp", "")),
                metadata=dict(item.get("metadata") or {}),
            )

    async def cancel(self, run_id: str) -> AgentRunStatus:
        data = await self._request("POST", f"/api/v1/sandbox/agent-runs/{run_id}/cancel")
        return AgentRunStatus(
            run_id=str(data["run_id"]),
            provider=self.name,
            status=str(data["status"]),
            used_tokens=int(data.get("used_tokens", 0)),
            used_seconds=int(data.get("used_seconds", 0)),
            used_cost_usd=float(data.get("used_cost_usd", 0.0)),
            error_detail=data.get("error_detail"),
        )

    async def collect_result(self, run_id: str) -> AgentPatchResult:
        data = await self._request("GET", f"/api/v1/sandbox/agent-runs/{run_id}/result")
        events = [
            AgentEvent(
                kind=str(ev.get("kind", "log")),
                message=str(ev.get("message", "")),
                timestamp=str(ev.get("timestamp", "")),
                metadata=dict(ev.get("metadata") or {}),
            )
            for ev in data.get("events", [])
        ]
        return AgentPatchResult(
            run_id=str(data["run_id"]),
            provider=self.name,
            diff_text=str(data.get("diff_text", "")),
            events=events,
            used_tokens=int(data.get("used_tokens", 0)),
            used_seconds=int(data.get("used_seconds", 0)),
            used_cost_usd=float(data.get("used_cost_usd", 0.0)),
        )


def select_coding_agent(
    settings: SandboxSettings,
    *,
    requested_agent: str | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> CodingAgent:
    """Select the configured isolated coding-agent adapter; fail closed if unconfigured."""
    chosen = (requested_agent or settings.default_agent).strip().lower()
    if chosen not in {"mini-swe-agent", "openhands"}:
        raise ValueError(f"Unsupported coding agent '{chosen}'.")
    target_url = (
        settings.openhands_runtime_url
        if chosen == "openhands" and settings.openhands_runtime_url
        else settings.runner_url
    )
    if not target_url:
        raise SandboxUnavailableError(
            "Isolated sandbox runner is not configured (SANDBOX_RUNNER_URL). "
            "Untrusted repository code cannot execute on the API host."
        )
    return HttpSandboxCodingAgent(
        name=chosen,
        runner_url=target_url,
        runner_token=settings.runner_token,
        timeout_seconds=settings.runner_timeout_seconds,
        http_client=http_client,
    )


def _matches_protected_pattern(path: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        prefix = pattern[:-3].rstrip("/")
        return path == prefix or path.startswith(f"{prefix}/")
    if pattern.startswith("*."):
        return path.endswith(pattern[1:])
    if pattern.endswith(".*"):
        return path.split("/")[-1].startswith(pattern[:-1])
    return path == pattern or path.split("/")[-1] == pattern


def parse_and_validate_patch(
    diff_text: str,
    *,
    allowed_paths: list[str],
    protected_paths: list[str] | None = None,
) -> PatchMetadata:
    """Parse a unified diff, compute its SHA-256 digest, and enforce scope/protected paths."""
    cleaned = diff_text.strip("\r\n")
    if not cleaned:
        raise ScopeViolationError("Agent produced an empty patch.")
    if "GIT binary patch" in cleaned or "Binary files " in cleaned:
        raise ScopeViolationError("Binary file modifications in patches are prohibited.")

    changed_files: list[str] = []
    added_lines = 0
    deleted_lines = 0
    for line in cleaned.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target == "/dev/null":
                continue
            target = target.removeprefix("b/").removeprefix("a/")
            if not is_safe_repo_path(target):
                raise ScopeViolationError(f"Unsafe path in diff: {target}")
            if target not in changed_files:
                changed_files.append(target)
        elif line.startswith("+") and not line.startswith("+++ "):
            added_lines += 1
        elif line.startswith("-") and not line.startswith("--- "):
            deleted_lines += 1

    if not changed_files:
        raise ScopeViolationError("Diff did not modify any valid repository file.")

    protected = protected_paths or list(DEFAULT_PROTECTED_PATHS)
    for path in changed_files:
        for pattern in protected:
            if _matches_protected_pattern(path, pattern):
                raise ScopeViolationError(
                    f"Patch modified protected path '{path}' (matched '{pattern}')."
                )
        if allowed_paths and not any(
            path == allowed or path.startswith(f"{allowed.rstrip('/')}/")
            for allowed in allowed_paths
        ):
            raise ScopeViolationError(
                f"Patch modified out-of-scope file '{path}'. Request a plan revision first."
            )

    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()
    return PatchMetadata(
        diff_text=cleaned,
        patch_sha256=digest,
        changed_files=changed_files,
        added_lines=added_lines,
        deleted_lines=deleted_lines,
    )


def verify_patch_digest(diff_text: str, expected_sha256: str) -> bool:
    computed = hashlib.sha256(diff_text.strip("\r\n").encode("utf-8")).hexdigest()
    return hmac.compare_digest(computed, expected_sha256)
