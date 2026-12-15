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
- Token scopes are explicit and opt-in: `tasks:read`, `tasks:write`, `repository:read`, `ci:read`, `workflow:run`, `workflow:control`, `tasks:approve`, `github:write`, and `executor:write`.
- Token use is bound to the owning user and requires approved workspace access. Revocation and expiry are enforced on every MCP HTTP request.

The MCP tool set includes:
- Task management: `create_contribution_task` (`tasks:write` + `repository:read`) verifies an open issue, performs zero-execution repository inspection, persists a commit-pinned context and creates a task through the existing task store. `list_my_tasks` (`tasks:read`) supports state/repository filters and bounded pagination.
- Read: `get_pipeline_status`, `debug_task`, `inspect_repository_context`, `read_scoped_source_files`, `get_recent_ci_runs`, and `get_ci_job_logs`.
- Planning: `replan_task` regenerates an owned task's plan from explicit repository-relative paths (`workflow:run`).
- Workflow control: `start_pipeline` (`workflow:run`) and `retry_failed_pipeline`, `pause_pipeline`, `resume_pipeline`, and `cancel_pipeline` (`workflow:control`).
- External executor fallback: `request_external_executor_fallback`, `get_external_executor_handoff`, `claim_external_executor_handoff`, `complete_external_executor_handoff`, and `fail_external_executor_handoff` (`executor:write`; fallback request also requires `workflow:control`).
- Repository forking: `fork_repository(repository_full_name)` (`github:write`) creates or returns the authenticated user's fork of a public upstream repository. It uses the existing per-user GitHub credential, requires the stored `public_repo` or `repo` scope, rejects private/disabled repositories, is idempotent for an existing fork of the same parent, and writes metadata-only success/failure records to `user_audit_events`.

`debug_task` is a read-only `tasks:read` tool that returns a bounded, owner-scoped diagnostic bundle including the saved plan and approved scope; it excludes prompts, patch/diff bodies, binary contents, and credentials. MCP clients discover the tool through the standard `tools/list` method. Clients that cache tool definitions must refresh/reconnect after an API release. Source inspection is pinned to the task's inspected commit and restricted to task-approved paths. `replan_task` accepts one to 25 safe repository-relative paths, validates them against the pinned task context, refuses to alter a running workflow, and calls the existing planner; it does not write source files or start a sandbox. CI log output is bounded and redacted. Repository files, issues, CI output, and generated content remain untrusted input.

Task creation is a persistence action, not a contribution write: it does not create a GitHub branch, commit, issue comment, pull request, or workflow run. It requires both `tasks:write` and `repository:read`, rejects closed issues and pull-request URLs, uses the authenticated user's GitHub credential, and stores a repository context pinned to the inspected commit. Existing task duplicate detection and daily quotas remain in force. Agent execution still requires an explicit `workflow:run` invocation.

Workflow tools call the existing durable orchestrator. Starting or retrying work is an explicit MCP tool invocation and requires the corresponding token scope. The backend continues to enforce AI_MODE, ownership, budgets, idempotency, sandbox validation, and the selected submission policy. MCP does not expose arbitrary filesystem writes or shell commands. The optional external executor path accepts only a bounded unified text diff after an owner-requested fallback from a failed Develop/Test stage. It validates paths, protected files, patch size, lease ownership, and added-line secrets; the existing Test stage then validates in the isolated sandbox. MCP cannot bypass patch approval, invoke GitHub write endpoints directly, or auto-merge a pull request.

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


## External coding-executor fallback

The OSS coding executor remains the default. A user may explicitly request an external MCP executor only after a failed Develop or Test checkpoint. The fallback is gated by the separate executor:write scope and workflow:control; it does not change GitHub permissions. The active Develop WorkflowStageRun stores the versioned handoff, lease, claim attempts and evidence, while the existing task patch metadata stores the exact diff and SHA-256. No additional table, queue, or state machine is introduced.

Only one MCP token may hold the 15-minute handoff lease at a time. Leases are bounded to 60–1800 seconds, may be claimed at most twice, and the fallback may be requested at most twice. A handoff can be completed only by the current lease owner. The same patch can be safely replayed after a lost response; a different patch cannot reuse the completed handoff. Expired abandoned handoffs fail closed after 24 hours and are reconciled by the existing worker supervisor. Cancellation terminalizes the handoff; resume is rejected until it is completed, failed or cancelled.

The external client receives only the versioned task contract and can read source only through the existing pinned-commit, approved-path MCP read tool. It submits a text diff; no arbitrary file-write, shell, secret, or GitHub credential capability is exposed. The existing isolated Test stage, review service, patch-hash-bound approval, and audited draft-PR gateway remain the only path to an upstream PR. No auto-merge is permitted.
