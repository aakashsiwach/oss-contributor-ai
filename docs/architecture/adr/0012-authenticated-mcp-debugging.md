# ADR-0012: Authenticated MCP debugging and workflow control

- **Status:** Accepted for implementation
- **Date:** 8 December 2026
- **Decision owners:** OSS Contributor AI project owner
- **Related:** ADR-0005 (PostgreSQL job queue), ADR-0006 (sandbox isolation), ADR-0007 (coding-agent adapter), ADR-0008 (Vercel Sandbox control plane), ADR-0009 (setup-time autonomy policy), ADR-0010 (FreeLLMAPI), ADR-0011 (agent/model selection)

## Context

The workspace already exposes task, repository-context, Build Monitor, and workflow APIs, but an external coding assistant cannot discover and call those capabilities through a standard tool protocol. The browser debug chat accepts pasted snippets only; it does not inspect workspace state, read source files, or operate the durable workflow.

A second backend or independent execution engine would duplicate existing authentication, task ownership, job orchestration, provider routing, sandbox isolation, and contribution policy. The integration should therefore expose the existing domain capabilities through MCP without moving lifecycle logic into the protocol layer.

## Decision

Add a Model Context Protocol server using the official Python SDK v2 and Streamable HTTP, mounted in the existing FastAPI API at `/mcp/`. Use the existing PostgreSQL database, authenticated GitHub user credentials, workflow orchestrator, agent registry, provider adapters, and sandbox control plane.

External MCP clients authenticate with user-created, revocable bearer tokens:
- Tokens are generated from the signed-in workspace and displayed once.
- Only SHA-256 token hashes are persisted.
- Tokens are user-owned, limited to five active tokens per user, and expire within at most 90 days.
- Token scopes are explicit: `tasks:read`, `repository:read`, `ci:read`, `workflow:run`, and `workflow:control`.
- Token use is bound to the owning user and requires approved workspace access. Revocation and expiry are enforced on every MCP HTTP request.

The initial tools are:
- Read: `list_my_tasks`, `get_pipeline_status`, `inspect_repository_context`, `read_scoped_source_files`, `get_recent_ci_runs`, and `get_ci_job_logs`.
- Explicit control: `start_pipeline`, `retry_failed_pipeline`, `pause_pipeline`, and `resume_pipeline`.

Source inspection is pinned to the task's inspected commit and restricted to task-approved paths. CI log output is bounded and redacted. Repository files, issues, CI output, and generated content remain untrusted input.

Workflow tools call the existing durable orchestrator. Starting or retrying work is an explicit MCP tool invocation and requires the corresponding token scope. The backend continues to enforce AI_MODE, ownership, budgets, idempotency, sandbox validation, and the selected submission policy. MCP cannot write files directly, run arbitrary shell commands, bypass patch approval, invoke GitHub write endpoints directly, or auto-merge a pull request.

## Deployment and transport

The hosted API serves Streamable HTTP at `/mcp/`; the Next.js frontend rewrites that route to the configured API proxy target so the dashboard can show one stable client endpoint. Production deployments must set:
- `MCP_ALLOWED_HOSTS`: exact public host and optional `host:*` entry accepted by the MCP transport (for example, the Vercel workspace hostname).
- `MCP_ALLOWED_ORIGINS`: explicit browser origins accepted by the MCP transport. Native desktop clients that omit Origin do not need a browser origin entry.

The server is stateless over Streamable HTTP. It is mounted into the existing FastAPI lifespan; no additional process, queue, service, or state store is introduced.

## Consequences

Positive:
- Claude Desktop, Cursor, and other MCP-compatible hosts can inspect workspace tasks, pinned source, pipeline status, and CI diagnostics.
- A user can trigger and control their own workflows from an MCP client without sharing GitHub or provider credentials with that client.
- All task, GitHub, agent, sandbox, and submission policy remains centralized in existing services.

Trade-offs:
- Users must create and configure a separate MCP token per client.
- Host/origin allowlists must be configured for the public deployment hostname.
- MCP calls to workflow tools can consume the user's model and sandbox budgets; scope selection and explicit calls make this opt-in.

## Security and rollout

- Never store raw MCP tokens or include them in logs, prompts, traces, or usage records.
- Revalidate token revocation, expiry, user approval, and tool scopes on each request.
- Read tools are owner-scoped and bounded. CI logs are available only for repositories already linked to the user's task history.
- MCP is a protocol adapter only. It does not own workflow state or execute repository code itself.
- PR submission remains governed by the existing server-side review/autonomy policy. Maintainers retain merge authority; the platform never auto-merges.
- Keep this feature behind review and CI. No production tokens, environment values, deployment, or workflow replay are part of this decision.
