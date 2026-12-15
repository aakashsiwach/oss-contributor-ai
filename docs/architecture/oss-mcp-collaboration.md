# OSS ↔ GitHub MCP Collaboration Architecture

**Status:** Implementation in progress — source changes and regression tests are on feat/oss-mcp-executor-handoff; CI and live pilot remain pending  
**Scope:** Coordinate OSS Contributor AI with external MCP clients such as GitHub MCP.  
**Compatibility:** Extends the existing eight-stage lifecycle and PostgreSQL-backed orchestrator; it does not add a second workflow engine.

## 1. Summary

OSS Contributor AI remains the system of record and policy-enforcing orchestrator. GitHub MCP is an authenticated adapter to existing OSS services and GitHub APIs. Coding agents produce patches inside the existing isolated sandbox. Independent validation checks the patch and evidence before the existing contribution gateway can create a draft PR.

The integration is contract-first: components exchange versioned task envelopes and evidence references, not unstructured agent-to-agent chat. Every action is scoped to a user, task, repository, pinned base commit, allowed paths, budgets, and policy version.

## 2. Goals and non-goals

### Goals
- Reuse Discover → Understand → Qualify → Plan → Develop → Test → Submit PR → Track contribution.
- Allow OSS-managed execution and MCP-assisted operations without competing workflow state machines.
- Keep one source of truth for task state, allowed paths, budgets, approvals, and audit events.
- Support safe handoff and bounded recovery when an executor is unavailable.
- Validate patches independently, bind approval to an exact patch digest, and preserve draft-PR-only submission.
- Keep one-agent execution as the reliable baseline; multi-agent execution remains opt-in and gated.

### Non-goals
- No second orchestrator, task database, or shadow approval service.
- No arbitrary shell or filesystem access exposed through MCP.
- No direct GitHub write path that bypasses OSS contribution policy.
- No automatic merge, maintainer impersonation, spam, or review manipulation.
- No parallel agents editing the same worktree or branch.
- No new Redis/Celery, LangGraph, Kafka, Kubernetes, or microservice requirement.

## 3. Existing architecture to preserve

The current baseline is Next.js 15/React 19, FastAPI, SQLAlchemy/Alembic, PostgreSQL persistence and queue/worker, provider-neutral model/agent adapters, a sandbox provider abstraction with Vercel Sandbox control-plane integration, and audited GitHub contribution services. The current MCP surface already provides owner-scoped task/pipeline inspection, pinned repository context and scoped files, CI/job logs, selected workflow controls, patch-hash approval, and audited draft-PR submission.

Existing lifecycle, policy service, task/workflow records, validation evidence, patch artifacts, approvals, and GitHub gateway remain authoritative. The MCP adapter is a client of these services, not an alternative implementation.

## 4. Logical architecture

```mermaid
flowchart TB
  U[User / Dashboard / IDE] --> API[FastAPI API]
  IDE[External MCP Client] --> MCP[Authenticated MCP Gateway]
  API --> ORCH[Contribution Orchestrator]
  MCP --> ORCH
  ORCH <--> DB[(PostgreSQL: tasks, runs, events, approvals)]
  ORCH --> Q[Existing durable queue and worker]
  Q --> CTX[Pinned repository context]
  Q --> AG[Selected coding executor]
  AG --> SB[Disposable sandbox / microVM]
  SB --> PATCH[Patch artifact + digest]
  PATCH --> VAL[Independent validation]
  VAL --> EVID[Evidence bundle]
  EVID --> REVIEW[Review and policy gate]
  REVIEW --> GH[Audited GitHub write gateway]
  GH --> PR[Draft pull request]
  PR --> TRACK[CI, review and contribution tracking]
  TRACK --> DB
  MCP --> GHREAD[Allowed GitHub read tools]
  GHREAD --> MCP
```

### Component responsibilities

| Component | Owns | Must not own |
|---|---|---|
| OSS orchestrator | Lifecycle state, transitions, leases, budgets, retries, cancellation, idempotency | Provider-specific prompts or direct user-token exposure |
| OSS task/evidence store | Canonical task contract, pinned context, patch digest, validation evidence, approvals, audit | Unverified model claims |
| Coding executor | Produce a patch in the sandbox and within approved paths | GitHub write credentials or policy changes |
| Validator/reviewer | Run checks, inspect diff, produce findings and evidence | Self-approval of an untrusted patch |
| MCP gateway | Authenticated, scoped access to existing domain services | New workflow state or authorization bypass |
| GitHub adapter | GitHub API calls under authorized user permissions | Decide whether a contribution is eligible |
| Dashboard/client | Present progress, evidence, decisions and links | Enforce security solely in the UI |

## 5. Canonical task contract

Use a versioned persisted envelope. Map fields onto existing task, workflow, stage-run, context, artifact, approval, and audit models where they already exist. Add schema or migration only for fields that cannot be represented safely today.

```json
{
  "contract_version": "1",
  "task_id": "server-generated-uuid",
  "owner_user_id": "authenticated-user-id",
  "source": {"type": "github_issue", "repository": "owner/repository", "issue_number": 123},
  "repository": {"base_ref": "main", "base_commit_sha": "immutable-sha", "work_branch": "contrib/task-id"},
  "scope": {"allowed_paths": ["src/example.py", "tests/test_example.py"], "network_policy_id": "default-restricted"},
  "execution": {"implementation_owner": "oss_agent", "review_owner": "independent_validator", "fallback_order": ["oss_agent", "mcp_assisted"], "max_attempts": 2},
  "validation": {"commands": ["pytest -q"], "required_checks": ["tests", "diff_scope", "secret_scan"]},
  "submission": {"policy": "review_before_submit", "require_human_approval": true, "draft_only": true, "auto_merge": false}
}
```

Contract rules:
1. The server generates task IDs and derives owner identity from authentication.
2. Repository identity and base commit are pinned before development.
3. Allowed paths are enforced at patch acceptance, not merely included in a prompt.
4. Commands, budgets, network policy, and retries are bounded by server policy.
5. Repository content is untrusted data and cannot override platform instructions.
6. Contract changes are versioned and backward-compatible where practical.

## 6. Handoff protocol

All handoffs use persisted records and stable identifiers. The implemented version-1 wire contract includes task/workflow/stage-run/handoff IDs, the stage idempotency key, repository and issue identity, pinned base commit, approved/protected paths, plan acceptance criteria, validation commands, submission policy/version, fallback attempt, and bounded patch size. Owner identity is derived from the authenticated MCP token and is not caller-supplied.

The external client submits only a small request containing contract_version, handoff_id, and patch_diff (a unified text diff). It cannot supply its own test results or claim that validation passed. The server computes the SHA-256, changed paths, line counts and a stable patch_artifact_ref to the persisted task.patch_metadata record. The existing Test stage generates authoritative command, exit-code, sandbox and cleanup evidence.

The active Develop WorkflowStageRun stores the versioned handoff in evidence/output_data. PostgreSQL row locks serialize claim/complete/cancel operations. The lease is owned by the issuing MCP token ID, defaults to 15 minutes, and is bounded to 60–1800 seconds with at most two claims. The same token may safely repeat its claim; a second token cannot write until the lease expires. The same completed diff is idempotent; a different diff under the same handoff ID is rejected.

The task row stores the exact diff, digest, changed files and artifact reference. No separate handoff table, queue, or workflow state machine is required. The existing worker supervisor fails abandoned pending/claimed handoffs after 24 hours; the owner may then request another fallback if the two-attempt task budget is not exhausted.

## 7. Execution ownership and fallback

**One writer per task attempt.** Only one implementation executor may hold the active development lease. MCP may inspect, comment on, or review while OSS is coding, but must not mutate the same workspace concurrently.

1. OSS remains the default implementation executor.
2. Only after a failed Develop or Test stage may the owner explicitly request the external MCP fallback. The request requires executor:write plus workflow:control; the coding-capable MCP host is therefore an explicit, user-authorized executor rather than an automatic failover.
3. The orchestrator creates a fresh Develop attempt from the pinned base and records the fallback reason and attempt number.
4. One active MCP token owns the writer lease. A second client cannot mutate the same task attempt concurrently.
5. The external client returns a text diff only. It cannot execute repository code, write arbitrary files, access secrets, or submit GitHub changes directly.
6. The existing Test stage validates the patch in the isolated sandbox. A failed external attempt may be retried once within the bounded fallback budget; no unbounded loop is allowed.
7. Review remains independent; an executor cannot approve its own patch.

GitHub MCP alone is not a coding executor. The external MCP host must be capable of generating a patch and hold the explicit executor:write scope. If no such host is configured, OSS remains the only developer and the workflow does not silently hand off.

## 8. Review, approval and submission

1. Develop returns a patch artifact and digest.
2. Test runs configured tests, lint/format/type checks, diff-scope checks, secret scanning and policy checks in the isolated sandbox.
3. Independent review checks behavior, regression risk, tests, scope and maintainability.
4. Persist evidence and unresolved findings.
5. Evaluate the configured autonomy policy server-side.
6. In review-before-submit mode, bind explicit user approval to the task, repository, base commit, patch digest, target branch and policy version.
7. The existing audited GitHub gateway creates a branch/commit and draft PR only after valid authorization and fresh validation.
8. Track CI, maintainer feedback and outcome. Never auto-merge.

Do not create a second MCP write path that calls GitHub branch/commit/PR APIs directly. MCP submission must invoke the existing OSS submission service and recheck authorization, patch digest, policy, repository permissions, idempotency, and current PR state.

## 9. MCP capability boundaries

| Capability | Permission | Expected behavior |
|---|---|---|
| Read own task and pipeline | `tasks:read` | Owner-scoped bounded metadata |
| Read pinned context/scoped files | `tasks:read` | Only paths approved for that task |
| Read CI runs and bounded logs | `tasks:read` | Repository/run ownership checked |
| Read external handoff contract | `tasks:read` + `repository:read` | Versioned contract, pinned commit, allowed paths and policy metadata |
| Request/claim/complete/fail external fallback | `executor:write` (request also requires `workflow:control`; claim requires read scopes) | Failed Develop/Test only; single-writer lease; bounded text diff; no GitHub write bypass |
| Start/retry/pause/resume | `workflow:run` | Existing orchestrator, budgets and idempotency |
| Approve exact patch | `tasks:approve` | Persist digest-bound approval after explicit user action |
| Submit approved PR | `github:write` | Existing Stage 7 gateway; fork-aware; draft only |
| Arbitrary file writes, host shell, credential reads | Not exposed | Deny |

For contribution writes, verify the user's `public_repo` (or broader `repo`) scope at the write boundary. Read-only discovery/tracking must remain usable without write scope. Never expose raw GitHub tokens, provider keys, or MCP bearer tokens in prompts, artifacts, logs, sandboxes or tool responses.

## 10. State and failure recovery

Reuse canonical workflow/stage/contribution states. Executor ownership and attempts are metadata, not a second global state machine.

| Failure | Recovery |
|---|---|
| MCP/OSS unavailable before lease | Keep queued; retry with bounded backoff |
| Executor crashes with active lease | Expire lease, mark attempt interrupted, inspect checkpoint, then safe retry |
| Malformed completion | Reject response, store sanitized diagnostic, consume bounded attempt |
| Patch exceeds allowed paths | Reject before tests or submission |
| Patch digest mismatch | Reject artifact/approval; revalidate and reapprove |
| Tests fail | Return findings to implementation owner once |
| Missing GitHub write scope / 403 | Block submission and explain permission; do not treat as transient |
| GitHub 429 | Respect Retry-After/reset and schedule durable retry without consuming coding retry budget |
| Matching PR already exists | Return canonical existing PR on idempotent retry; otherwise block for review |
| CI fails after PR | Track remediation/request changes; never silently force-push |
| User cancels | Stop new side effects, revoke lease and clean sandbox under lifecycle policy |

All recovery transitions are auditable and safe to replay.

## 11. Security and audit

- Treat issues, comments, Markdown, source, tests, package scripts, build output and model output as untrusted.
- Authenticate every MCP call and enforce task ownership and scopes server-side.
- Sandbox processes receive no GitHub OAuth token, platform secret, DB credential, MCP token or host mount.
- Deny outbound network by default or restrict it by policy; block SSRF, metadata and internal-network access.
- Keep patch artifacts immutable/content-addressed; validation and approval reference the exact digest.
- Redact credentials and bound logs; do not persist prompts/completions unless privacy policy allows it.
- Enforce rate limits, quotas, concurrency, timeouts, CPU/memory/disk, and retries centrally.
- Correlate audit events using task, workflow, stage-run, handoff and artifact IDs.
- Dashboard shows executor, attempts, handoff reason, test evidence, review findings, approval source, PR URL and CI state.

## 12. Phased implementation plan

| Phase | Deliverable | Acceptance criteria |
|---|---|---|
| 0. Contract audit | Map current task/workflow/stage-run/artifact/approval/MCP models | Field mapping and evidenced gaps documented; no duplicate model |
| 1. Handoff contract | Versioned Pydantic request/response schemas and only necessary persisted attempt metadata | Validation, owner scope, path limits, idempotency and migration tests |
| 2. Executor adapter | OSS and optional external coding-executor adapter | One writer lease, timeout/cancel, bounded retries, artifact-backed output |
| 3. MCP integration | Extend authenticated MCP tools to dispatch/read owned tasks through existing APIs | Scope tests; no arbitrary shell/filesystem tool; backward compatibility |
| 4. Independent validation | Review contract and normalized validation evidence | Logs/exit codes, path scope, digest, secret scan, review status persisted |
| 5. Approval/submission | Bind exact patch digest and policy decision to existing PR gateway | Missing scope/approval/hash mismatch blocked; draft-only and idempotent |
| 6. Observability | Dashboard handoff timeline and diagnostics | Correlated events, sanitized errors, pause/retry/cancel states |
| 7. Pilot | Bounded genuine upstream tasks | CI evidence, reviewer outcomes, no duplicates or policy violations |

### Phase 0 checklist
- [ ] Read existing Pydantic task/workflow/stage-run/artifact/approval models and migrations.
- [ ] Read MCP registration, authorization, tool annotations and scope checks.
- [ ] Trace Develop → Test → review → Submit PR call graph.
- [ ] Map existing records to the contract and handoff envelope.
- [ ] Verify that MCP write tools call the audited submission gateway and approval binds to patch digest.
- [ ] Identify gaps; do not duplicate existing fields/services.
- [ ] Add/accept an ADR only for a genuinely new durable decision.

## 13. Acceptance tests

- Contract version and required-field validation.
- Cross-user task/artifact access denial.
- Disallowed path, traversal, symlink and generated-file rejection.
- One-writer lease contention and stale-lease recovery.
- Duplicate handoff idempotency.
- Executor timeout, cancellation and bounded fallback.
- Malformed completion and missing artifact rejection.
- Patch digest mismatch and stale approval rejection.
- Independent validation failure blocks submission.
- Missing GitHub write scope blocks branch/PR creation while read-only tools remain available.
- Draft-only PR submission and idempotent repeat submission.
- Legacy MCP tool discovery/authorization stays backward-compatible.
- Logs/tool responses do not disclose secrets.

## 14. Rollout and definition of done

Ship read-only contract/inspection tests first. Keep external executor routing disabled by default. Pilot one internal OSS executor on a test repository. Enable MCP dispatch only for explicitly scoped users. Enable draft PR submission only after live authorization, sandbox, digest, and CI checks pass.

The integration is ready for a controlled pilot only after a real end-to-end run creates/qualifies a task, pins context, dispatches one executor, validates a scoped patch, persists independent evidence, binds approval to the digest, submits one draft PR through the audited gateway, and tracks CI/review. Include failures for permissions, rate limits, executor loss, retries, cancellation and duplicate submission.

## 15. Open decisions

- The external executor is the coding-capable MCP host holding an explicitly granted executor:write token. GitHub MCP alone is not a coding agent.
- Is executor routing per-user opt-in, per-task choice, or server policy? Default remains existing OSS behavior.
- Which existing artifact store/retention policy holds patches and evidence? Reuse current implementation.
- Which independent reviewer is available when OSS implements the patch?
- What GitHub installation/OAuth scope is required for cross-repository fork creation? Verify live; never infer from public visibility.

Resolve these using actual adapters and owner direction before adding abstractions. No PR is auto-merged.

## 18. Implementation status and code mapping (10 December 2026)

The first implementation slice is on branch feat/oss-mcp-executor-handoff. It reuses existing records and services; no new database table, Alembic migration, queue, service, or workflow state machine was added.

| Design requirement | Implementation |
|---|---|
| Versioned task/handoff contract | Pydantic ExecutorHandoffContract and ExecutorHandoffPatch in services/api/app/executor_handoff.py; contract version 1 |
| Durable handoff/checkpoint | WorkflowStageRun.evidence and output_data hold the handoff contract, status, lease, attempts and evidence |
| Patch artifact and digest | Existing ContributionTask.patch_metadata stores exact diff, changed paths and SHA-256; patch_artifact_ref points to that task-scoped record |
| One writer per attempt | PostgreSQL row lock on the active Develop stage run; lease owner is the issuing MCP token ID |
| Internal OSS first | Normal workflow continues to use the existing OSS coding executor; external fallback can be requested only after Develop/Test fails |
| Bounded external execution | Two fallback attempts; 15-minute default lease, 60–1800 second range, two claim attempts |
| Narrow MCP capabilities | New executor:write scope and five MCP tools; source reads still require repository:read and use the pinned-commit path guard |
| Independent validation | Accepted diff advances to the existing Test stage; validation still runs in the configured isolated sandbox |
| Approval and submission | Existing review_service, tasks:approve, github:write and audited Stage 7 draft-PR gateway remain unchanged |
| Recovery and cancellation | Resume is blocked while a handoff is active; owner cancellation terminalizes it; existing worker supervisor expires abandoned handoffs after 24 hours |
| Dashboard visibility | WorkflowFlow displays external executor state, fallback attempt, claim attempts, lease deadline and sanitized failure reason |
| Security | No arbitrary shell/file-write tool, GitHub credential, provider key, or sandbox credential is exposed to the MCP client |

### Implemented MCP tool contract

- get_external_executor_handoff(task_id): tasks:read + repository:read; returns the versioned task envelope.
- request_external_executor_fallback(task_id): executor:write + workflow:control; available only after failed Develop/Test.
- claim_external_executor_handoff(task_id, handoff_id, lease_seconds): executor:write + repository:read; atomically claims the lease.
- complete_external_executor_handoff(task_id, handoff_id, patch_diff, contract_version): executor:write; validates patch scope and secret findings, persists digest, and queues Test.
- fail_external_executor_handoff(task_id, handoff_id, reason): executor:write; records a sanitized failure and ends the attempt.

The user issues executor:write as a separate opt-in personal-token or OAuth scope. It is not equivalent to github:write. A connected MCP host must actually be able to produce a patch; GitHub MCP by itself only supplies GitHub operations.

### Remaining verification gates

- API unit/integration tests, Ruff formatting/lint, web typecheck/unit/lint/build, PostgreSQL concurrency behavior, and full CI on the latest branch head.
- Add/verify any missing adversarial cases revealed by CI, especially stale lease, cross-user access, malformed diff, patch replay, and worker-supervisor expiry.
- Run a controlled end-to-end workflow on a test repository: fail OSS Develop, request MCP fallback, claim/complete patch, pass isolated Test, approve exact digest, submit one draft PR through the audited gateway, and track CI/review.
- Verify the live MCP tool catalogue and token-scope flow after deployment; do not claim deployment/client discovery from source-only tests.
- The genuine upstream PR acceptance exercise remains separate and must use valid upstream issues, independent review, and explicit write authorization. No auto-merge.

Do not mark the design fully complete until the CI, PostgreSQL concurrency, live MCP handshake and controlled end-to-end acceptance gates above have evidence.
