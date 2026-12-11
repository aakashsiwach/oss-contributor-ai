"""Provider-neutral coding executor adapter for the existing Develop stage.

The OSS-managed executor is the only registered implementation by default. External
MCP connections are not implicitly treated as coding executors and cannot gain
sandbox or repository-write access through this registry.
"""

from __future__ import annotations

import re
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.orm import Session


class CodingExecutor(Protocol):
    """Bounded executor contract consumed by the existing workflow runner."""

    name: str

    async def execute(
        self,
        task_id: UUID,
        session: Session,
        owner: Any,
        request: Any,
        payload: Any,
    ) -> Any: ...


class OSSManagedCodingExecutor:
    """Adapter for the platform's existing sandbox-backed coding implementation."""

    name = "oss_agent"

    async def execute(
        self,
        task_id: UUID,
        session: Session,
        owner: Any,
        request: Any,
        payload: Any,
    ) -> Any:
        # Resolve the canonical task execution function lazily. The runner keeps a
        # narrow patch seam for tests and alternate in-process execution adapters.
        from app.contribution_workflow_runner import execute_task

        return await execute_task(task_id, session, owner, request, payload)


_EXECUTORS: dict[str, CodingExecutor] = {"oss_agent": OSSManagedCodingExecutor()}


def get_coding_executor(name: str) -> CodingExecutor:
    """Resolve a server-registered executor; unknown/user-supplied names fail closed."""
    executor = _EXECUTORS.get(name)
    if executor is None:
        raise ValueError(f"Coding executor '{name}' is not configured.")
    return executor


def register_coding_executor(executor: CodingExecutor) -> None:
    """Register a server-owned adapter during application composition.

    This function is intentionally not exposed through HTTP or MCP. A future external
    adapter must implement the same bounded sandbox contract and pass its own security
    and reliability review before it can be registered.
    """
    name = str(getattr(executor, "name", "")).strip()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", name) or name == "oss_agent":
        raise ValueError("External coding executor must have a distinct valid name.")
    if name in _EXECUTORS:
        raise ValueError(f"Coding executor '{name}' is already registered.")
    _EXECUTORS[name] = executor
