# MCP task diagnostics

Use the authenticated MCP `debug_task(task_id)` read tool as the first stop when a contribution task fails or behaves unexpectedly.

## Diagnostic bundle

The tool returns one owner-scoped snapshot containing:

- Task identity, repository, pinned commit, state, budget counters, plan and approved scope.
- Every workflow phase attempt, timestamps, duration, bounded input/output metadata, evidence and error.
- Append-only task audit timeline with state transitions and actors.
- Queue jobs, attempts, worker identity, lease expiry, scheduled retry time and terminal errors.
- Coding checkpoint metadata, patch/validation metadata, artifact hashes and sizes.
- Sandbox lifecycle, cleanup status, exit code, resource usage and redacted log excerpt.
- Content-free model usage: provider/model, role, latency, token counts, cost metadata, fallback and error code.
- Human approvals, submission attempt and pull-request state.
- Latest synchronized GitHub Actions snapshots for the task repository.
- A normalized `issues` list linking failures to their phase and attempt.

## Recommended debugging sequence

1. Call `debug_task(task_id)`.
2. Start at the earliest failed phase, not only the latest workflow error.
3. Correlate the phase attempt with its audit events, queue lease, sandbox lifecycle and model usage.
4. If the phase is CI-related, use `get_recent_ci_runs(repository)` and `get_ci_job_logs(repository, run_id, job_id)` when the repository has synchronized CI history.
5. Use `inspect_repository_context` and `read_scoped_source_files` only when source evidence is needed.
6. Choose a recovery action only after classifying the issue as transient, deterministic, policy/scope-related, or an approval gate.

## Security and limits

The diagnostic bundle deliberately excludes model prompts, patch/diff bodies, binary artifact contents, credentials and authorization headers. Repository content, issue descriptions, CI logs and model output remain untrusted data. Read tools do not change workflow state. Retry, resume, pause and re-plan tools retain their existing scopes, approval requirements, and bounded retry behavior. The platform never auto-merges pull requests.

CI data in `debug_task` is the latest synchronized snapshot, not a live GitHub query. If no snapshot exists, the tool says so rather than implying that CI passed.


## MCP client tool discovery

The API registers diagnostics as an MCP tool, not as a separate REST endpoint. After authenticating to `/mcp/`, clients should perform the MCP initialization handshake and call `tools/list`. The returned list must include `debug_task` with a required `task_id` string and a read-only annotation. Clients that cache tool definitions must refresh/reconnect after the API release; a stale client-side tool catalogue cannot be repaired by changing task permissions.

The diagnostic tool requires only `tasks:read`. It is safe to call before source reads or workflow actions and does not consume model/sandbox execution budget. `get_github_write_status()` also requires `tasks:read` and reports separately whether the MCP token has `github:write` and the connected GitHub OAuth credential has `public_repo`/`repo`; it never exposes credentials.


## MCP contribution write tools

MCP clients may request two additional opt-in scopes: `tasks:approve` and `github:write`. `approve_task_patch(task_id, patch_sha256, comment)` calls the existing review service and creates a hash-bound approval for the authenticated user's task; it does not manufacture or skip validation. `submit_approved_task_pr(task_id, title, body, branch_name)` calls the existing audited Stage 7 gateway, which verifies task state, matching approval, current patch digest, allowed/protected paths, and the user's GitHub `public_repo`/`repo` scope before creating a fork branch, commits and a draft PR. `add_task_discussion_comment(task_id, body, pull_request_number?)` posts a user-requested comment only to the task's source issue or the exact PR already recorded for that task. The body is bounded and the audit log stores its SHA-256 and length, not its contents. It requires `github:write` plus the connected account's `public_repo`/`repo` permission. The platform still does not expose arbitrary repository/issue targets, raw tokens, arbitrary file writes, or merge operations. No tool auto-merges.


## Versioned task handoff and executor visibility

The MCP tool catalogue includes `dispatch_task(task_id, contract_version?, handoff_id?)` with the `workflow:run` scope. It dispatches only an owned task through the existing PostgreSQL-backed Contribution Orchestrator. Contract version `1` is validated; a caller-supplied handoff ID is namespaced to the authenticated owner/task and a conflicting replay is rejected. Legacy `start_pipeline(task_id)` remains supported and returns the persisted handoff envelope.

The durable queue payload contains the validated task contract and stage handoff, including a server-derived reason (`initial_dispatch`, `next_stage`, or `retry_or_recovery`). When a worker starts the stage, the stage-run input records the generated `stage_run_id` and the current queue writer lease (job, worker and expiry). The stage evidence records a completion envelope bound to the same task, workflow, stage-run and handoff IDs. The worker lease is checked before execution, renewed during long work, and fenced on terminal job updates; losing the heartbeat cancels the in-flight execution. `get_pipeline_status` exposes bounded handoff, lease and completion metadata; patch bodies, prompts and credentials remain excluded.

The only registered coding executor is `oss_agent`, which adapts the existing sandbox-backed coding implementation. A GitHub MCP connection is not treated as a coding executor. External coding-executor fallback remains disabled until a concrete adapter is selected, reviewed and registered by the server. Existing approval and `submit_approved_task_pr` tools continue to use the audited Stage 7 gateway, require their existing scopes and GitHub write permission, and create draft PRs only.


The `executor` value in a stage handoff is stage-specific (for example, `platform_discovery`, `platform_validator`, or `github_submission_gateway`). This is distinct from `task_contract.execution.implementation_owner`, which identifies the coding executor and defaults to `oss_agent`. Only Develop resolves a coding executor from the server registry; other stage labels describe existing platform services, not separately deployed agents.


The handoff envelope includes the stage attempt and references to the pinned repository context and persisted coding checkpoint. Legacy v1 payloads can resume when optional fields were omitted; any conflicting task, scope, executor, attempt or artifact-reference value is rejected.


### Owner-scoped task creation

The MCP `create_task` tool requires the explicit `tasks:write` scope. It accepts a user-owned pinned repository-context ID (available in `list_my_tasks` and `inspect_repository_context`) and a canonical GitHub issue URL, then calls the existing task-store service. It does not create a workflow or perform GitHub writes; call `dispatch_task` separately. Duplicate active tasks return the existing task ID. The default personal-token scopes remain read-only, so task creation must be explicitly granted by the user.
