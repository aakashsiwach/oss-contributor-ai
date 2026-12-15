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

## MCP repository forking

`fork_repository(repository_full_name)` creates or returns the authenticated user's fork of a public upstream repository. It requires the MCP `github:write` scope and the connected GitHub credential's `public_repo` (or broader `repo`) scope. The tool validates the exact `owner/repository` identifier, rejects private or disabled repositories, creates the fork under the signed-in user's personal account, and returns the fork URL. Repeating the call for the same upstream is safe: an existing fork with the matching parent is returned without creating another. A conflicting same-name repository is rejected. The action records metadata-only success/failure in the user audit log; tokens and request bodies are never recorded.

## MCP task creation and tracking

MCP clients can create a saved contribution task with `create_contribution_task` when the token has both `tasks:write` and `repository:read`.

Required arguments are `repository_full_name` (owner/name), `issue_number`, and `title`. Optional arguments are `task_description`, `allowed_paths` (up to 25 unique safe repository-relative paths), and `ref`. The server checks the issue using the authenticated user's GitHub credential, rejects pull requests and closed issues, and inspects the repository without executing repository code. It persists a repository context at the inspected commit and creates the task through the existing task store. Existing owner isolation, duplicate active issue protection, and daily task quotas remain in force.

Creating a task does not create a branch, commit, issue comment, or pull request, and does not start an agent workflow. The response includes the new `task_id` and `context_id`; call `replan_task` with explicit safe paths and then `start_pipeline` as separate, explicit workflow actions when appropriate. GitHub contribution writes still require the separate approval and GitHub authorization gates.

`list_my_tasks` requires `tasks:read` and supports optional `state` and `repository_full_name` filters plus bounded `page` and `limit` pagination. Its response includes total count, task state, workflow stage/status, and creation/update timestamps.


## External MCP coding-executor fallback

The internal OSS coding executor remains the default. An owner may explicitly request a bounded external MCP executor fallback only after a workflow fails in **Develop** or **Test**. The client must have the executor:write and workflow:control scopes; it also needs tasks:read and repository:read to inspect the handoff contract and pinned source files.

1. Call request_external_executor_fallback(task_id) after inspecting debug_task(task_id). This retries the failed checkpoint and pauses at Develop with a versioned handoff contract.
2. Call get_external_executor_handoff(task_id) and claim_external_executor_handoff(task_id, handoff_id, lease_seconds). A single token owns the active lease; the default lease is 15 minutes, bounded to 60–1800 seconds, with at most two claims.
3. Use read_scoped_source_files(task_id, paths) to read files at the immutable pinned commit and only inside the task's approved paths.
4. Return a unified text diff using complete_external_executor_handoff(task_id, handoff_id, patch_diff, contract_version). The server checks the contract version, lease owner/expiry, diff size, safe paths, protected paths, and added-line secret findings. The exact patch digest is persisted on the task and in the stage evidence.
5. The existing Test stage then runs in the configured isolated sandbox. A patch is not considered validated merely because MCP accepted its diff. Existing review/approval and Stage 7 GitHub submission policy remain mandatory.

If the executor cannot produce a patch, call fail_external_executor_handoff(task_id, handoff_id, reason). The owner may request a second bounded fallback attempt; the system never loops indefinitely. A handoff cannot be resumed while its lease is active. The owner can cancel it, and the worker supervisor expires an abandoned handoff after 24 hours. Completion retries with the exact same patch are idempotent; a different patch under a completed handoff is rejected.

The executor:write scope is distinct from github:write: it allows claiming and submitting a scoped patch only. It does not grant GitHub branch/commit/PR access, arbitrary shell execution, arbitrary file writes, secrets, or approval. All repository tests and validation remain in the existing sandbox, and all GitHub writes remain behind the audited submission gateway. GitHub MCP by itself is not a coding executor; the MCP host must be an actual coding-capable client explicitly granted this scope.
