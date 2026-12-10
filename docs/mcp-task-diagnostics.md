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

The diagnostic tool requires only `tasks:read`. It is safe to call before source reads or workflow actions and does not consume model/sandbox execution budget.
