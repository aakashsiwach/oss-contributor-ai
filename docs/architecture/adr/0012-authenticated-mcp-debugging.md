# ADR-0012: Authenticated MCP debugging and workflow control

- **Status:** Implemented in the API; deployment/client discovery verification remains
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
- Token scopes are explicit and least-privilege: `tasks:read`, `tasks:write`, `repository:read`, `ci:read`, `workflow:run`, `workflow:control`, `tasks:approve`, and `github:write`. Read-only defaults remain unchanged.
- Token use is bound to the owning user and requires approved workspace access. Revocation and expiry are enforced on every MCP HTTP request.

The initial tools are:
- Read: `list_my_tasks`, `get_pipeline_status`, `debug_task`, `inspect_repository_context`, `read_scoped_source_files`, `get_recent_ci_runs`, and `get_ci_job_logs`.
- Planning: `replan_task` regenerates an owned task's plan from explicit repository-relative paths (`workflow:run`).
- Workflow control: `start_pipeline` (backward-compatible, `workflow:run`), versioned `dispatch_task(task_id, contract_version, handoff_id?)` (`workflow:run`), and `retry_failed_pipeline`, `pause_pipeline`, and `resume_pipeline` (`workflow:control`).

`debug_task` is a read-only `tasks:read` tool that returns a bounded, owner-scoped diagnostic bundle including the saved plan and approved scope; it excludes prompts, patch/diff bodies, binary contents, and credentials. MCP clients discover the tool through the standard `tools/list` method. Clients that cache tool definitions must refresh/reconnect after an API release. Source inspection is pinned to the task's inspected commit and restricted to task-approved paths. `replan_task` accepts one to 25 safe repository-relative paths, validates them against the pinned task context, refuses to alter a running workflow, and calls the existing planner; it does not write source files or start a sandbox. CI log output is bounded and redacted. Repository files, issues, CI output, and generated content remain untrusted input.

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


## ChatGPT custom MCP OAuth interoperability

The ChatGPT custom MCP connection uses the same FastAPI MCP resource server and the stable public Vercel origin; no second backend or authorization service is introduced.

The authorization layer exposes:
- RFC 9728 protected-resource metadata at `/.well-known/oauth-protected-resource` and the path-aware `/.well-known/oauth-protected-resource/mcp`.
- RFC 8414 authorization-server metadata at `/.well-known/oauth-authorization-server`.
- RFC 7591 public dynamic client registration at `/oauth/register`.
- Authorization-code + PKCE (S256) at `/oauth/authorize`, followed by token exchange at `/oauth/token`.
- Rotating refresh tokens when the registered public client requests the refresh-token grant.

The public MCP resource identifier is `{MCP_PUBLIC_URL}/mcp/`. The authorization server returns the same issuer in resource metadata and authorization metadata, echoes the `resource` value through authorization and token exchange, and includes the issuer identifier on successful and denied authorization redirects. The OAuth access token is an opaque MCP bearer token; only its SHA-256 hash, approved scopes, owning user, OAuth client id, and resource audience are persisted. The MCP middleware re-checks owner approval, expiration, revocation, scopes at tool invocation, and the OAuth resource audience on every request. Refresh rotates both access and refresh hashes. Existing manually issued `ossmcp_` desktop/IDE tokens remain accepted, but they are not used for ChatGPT OAuth.

Users authenticate with the existing GitHub sign-in session and see a consent screen listing requested tool scopes before a one-use authorization code is issued. OAuth does not grant additional GitHub permissions or bypass the workflow approval, sandbox, or contribution submission controls.

The Next.js proxy must forward `/.well-known/*` and `/oauth/*` to the same API origin as `/mcp/*`. Production must set `MCP_PUBLIC_URL` to the exact public HTTPS origin, and configure the MCP host/origin allowlists. Implementation and regression tests are on `feature/chatgpt-mcp-oauth`; do not call this production verified until CI passes and the ChatGPT connection completes an end-to-end handshake.


## Versioned handoff implementation

The durable task handoff is a versioned Pydantic contract in `app/handoff_contracts.py`. The existing `BackgroundJob.payload` stores the stage handoff; `WorkflowStageRun.input_data` stores the resolved stage-run ID and the active queue writer lease; `WorkflowStageRun.evidence` stores a completion contract bound to task/workflow/stage-run/handoff IDs. This reuses existing persistence and does not add a parallel task table or migration.

The worker resolves the server-registered coding executor through `app/coding_executor.py`. Only `oss_agent` is registered by default and it delegates to the existing sandbox-backed `execute_task` implementation. External executor registration is a server-side extension point only; no MCP client can register an executor, choose arbitrary shell tools, or gain sandbox/GitHub credentials. GitHub MCP is an integration adapter, not a coding agent.

The `dispatch_task` tool is owner-scoped and requires `workflow:run`. It rejects unsupported contract versions, unsafe idempotency IDs, and conflicting handoff replays. Stage handoffs preserve the pinned repository SHA, approved path scope, bounded budgets, submission policy, and draft-only/no-auto-merge contract. Existing `tasks:approve` and `github:write` scopes and the audited Stage 7 gateway remain the only path to contribution submission.


### Handoff execution and lease fencing

The implementation also records a server-derived handoff reason (`initial_dispatch`, `next_stage`, `retry_or_recovery`) and exposes it in the task workspace. The existing PostgreSQL queue lease is treated as the sole writer lease: stage execution requires a live claimed job, the heartbeat cancels execution when ownership is lost, and success/failure/rate-limit transitions are fenced by the current worker ID and unexpired lease. Database-side status expressions preserve concurrent cancellation.


The `create_task` MCP tool requires `tasks:write`, an owner-scoped pinned repository context, and a canonical GitHub issue URL. It delegates to the existing task store, returns the new task ID and pinned commit, and does not start a workflow or perform GitHub writes. `dispatch_task` separately requires `workflow:run`.
