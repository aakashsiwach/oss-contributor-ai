# OSS ↔ GitHub MCP Collaboration Architecture

**Status:** Proposed implementation design  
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

### Stage executor identity

The handoff's `executor` identifies the component responsible for that lifecycle stage; it is not the same as the task's coding `implementation_owner`. Current server-owned stage labels are:

| Lifecycle stage | Executor label |
|---|---|
| Discover | `platform_discovery` |
| Understand | `platform_context` |
| Qualify | `platform_qualification` |
| Plan | `plan_executor` |
| Develop | `oss_agent` |
| Test | `platform_validator` |
| Submit PR | `github_submission_gateway` |
| Track contribution | `platform_tracker` |

Only `oss_agent` is a registered coding executor. The other labels identify existing deterministic services or the audited GitHub gateway; they do not imply that separate agents or MCP clients execute those stages. The task contract's `execution.implementation_owner` remains `oss_agent` by default. External coding execution is only possible for Develop after an adapter and server-side selection policy are explicitly configured.

## 5. Canonical task contract

Use a versioned persisted envelope. Map fields onto existing task, workflow, stage-run, context, artifact, approval, and audit models where they already exist. Add schema or migration only for fields that cannot be represented safely today.

```json
{
  "contract_version": "1",
  "task_id": "server-generated-uuid",
  "owner_user_id": "authenticated-user-id",
  "source": {
    "repository": "owner/repository",
    "issue_number": 123,
    "issue_url": "https://github.com/owner/repository/issues/123"
  },
  "repository": {
    "repository_full_name": "owner/repository",
    "base_ref": "main",
    "base_commit_sha": "immutable-commit-sha"
  },
  "scope": {
    "allowed_paths": ["src/example.py", "tests/test_example.py"],
    "blocked_paths": [".github/workflows/**"],
    "network_policy_id": "configured-sandbox-policy"
  },
  "execution": {
    "implementation_owner": "oss_agent",
    "review_owner": "independent_validator",
    "fallback_order": [],
    "max_attempts": 2,
    "timeout_seconds": 1800
  },
  "validation": {
    "commands": ["pytest -q"],
    "required_checks": ["tests", "diff_scope", "secret_scan"]
  },
  "submission": {
    "policy": "review_before_submit",
    "require_human_approval": true,
    "draft_only": true,
    "auto_merge": false
  }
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

All handoffs use persisted records and stable identifiers. A handoff carries contract version, task/workflow/stage-run IDs, stage and attempt, idempotency key, server-derived handoff reason, stage-specific executor, action, pinned repository-context and persisted coding-checkpoint references, allowed paths, bounded budget, and expected output artifact types. The task's coding implementation owner is separately recorded in the task contract.

A completion carries task/workflow/stage-run/handoff IDs, status, optional patch SHA-256 digest, patch attachment IDs, changed paths, executed validation commands, exit codes, limitations, optional stable failure code, and completion timestamp. Large patches and logs are stored as artifacts, not copied into unbounded tool responses.

The server validates ownership, active lease, contract version, artifact provenance, path scope, digest, and expected state before accepting a completion. Duplicate handoffs with the same idempotency key return the existing result.

## 7. Execution ownership and fallback

**One writer per task attempt.** Only one implementation executor may hold the active development lease. MCP may inspect, comment on, or review while OSS is coding, but must not mutate the same workspace concurrently.

1. OSS is the preferred implementation executor when enabled and healthy.
2. If OSS fails before producing a patch, the orchestrator may assign a fresh attempt to an MCP-assisted coding executor only when an actual coding executor is configured.
3. If a patch exists but validation fails, return structured findings to the same executor for one correction attempt.
4. A retry starts from the pinned base and recorded attempt artifacts, not an untracked mutable workspace.
5. After two failed correction cycles, mark the stage blocked/failed and surface diagnostics.
6. Review is independent from implementation; an executor must not approve its own patch.

A GitHub MCP connection alone is not a coding executor and does not provide arbitrary repository editing or sandbox execution. Without a separately configured coding executor, MCP remains a GitHub/review/submission adapter and OSS remains the developer.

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
| Create an issue task from an owned pinned context ID | `tasks:write` | Owner-scoped, issue URL validated, duplicate-safe; does not start execution |
| Read own task and pipeline | `tasks:read` | Owner-scoped bounded metadata |
| Read pinned context/scoped files | `tasks:read` | Only paths approved for that task |
| Read CI runs and bounded logs | `tasks:read` | Repository/run ownership checked |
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
| 3. MCP integration | Extend authenticated MCP tools to create/read/dispatch owned tasks through existing APIs | `tasks:write` for creation, `tasks:read` for inspection, `workflow:run` for dispatch; no arbitrary shell/filesystem tool; backward compatibility |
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

- Which external coding executor, if any, implements MCP fallback? GitHub MCP alone is not a coding agent.
- Is executor routing per-user opt-in, per-task choice, or server policy? Default remains existing OSS behavior.
- Which existing artifact store/retention policy holds patches and evidence? Reuse current implementation.
- Which independent reviewer is available when OSS implements the patch?
- What GitHub installation/OAuth scope is required for cross-repository fork creation? Verify live; never infer from public visibility.

Resolve these using actual adapters and owner direction before adding abstractions. No PR is auto-merged.

## 18. Implementation trace (11 December 2026)

The Phase 0 source audit is recorded in [the implementation audit](implementation-audit.md). The first implementation branch reuses the existing models and adds:

- `services/api/app/handoff_contracts.py`: versioned task, stage handoff and completion contracts with repository/issue, path, digest and budget validation.
- `services/api/app/coding_executor.py`: server-side executor protocol/registry; the existing sandbox-backed `oss_agent` is the only enabled adapter.
- `workflow_orchestrator.py` and `worker.py`: persist/validate stage handoffs in the PostgreSQL queue and stage-run records, enforce the queue writer lease, and persist completion evidence.
- `mcp_server.py`: owner-scoped `dispatch_task` with contract-version and handoff-idempotency validation; `start_pipeline` remains compatible; pipeline status includes bounded handoff, lease and completion metadata.
- `task-workspace.tsx`: shows executor, handoff ID, worker lease, completion status, patch digest, changed paths and validation commands. Existing validation, approval history and PR/CI panels continue to provide their evidence.
- Regression coverage: `test_handoff_contracts.py`, `test_handoff_worker.py`, MCP dispatch tests, and workflow completion evidence tests.

**Verification status:** source implementation and tests added; latest branch-head CI is the acceptance gate. Do not call the integration complete until API lint/format, SQLite/PostgreSQL, web, and E2E jobs pass. No external coding executor is enabled; selecting and provisioning one remains an explicit owner decision. The real upstream contribution pilot and live deployment checks remain separate rollout gates.


## 19. Implementation phase status (11 December 2026)

| Phase | Status | Evidence / boundary |
|---|---|---|
| 0. Contract audit | Complete | See [implementation audit](implementation-audit.md); existing task/workflow/queue/stage/evidence/approval records were mapped. |
| 1. Handoff contract | Implemented; CI gate | Pydantic v1 task, stage-handoff and completion contracts are persisted in existing BackgroundJob and WorkflowStageRun JSON. |
| 2. Executor adapter | Implemented for OSS executor; external fallback disabled | Server-side registry routes Develop/self-healing to the existing sandbox-backed `oss_agent`; no external coding executor has been selected. |
| 3. MCP integration | Implemented; CI gate | Owner-scoped `dispatch_task`, idempotency validation, backward-compatible `start_pipeline`, and bounded pipeline status metadata. |
| 4. Independent validation | Reuses existing Test stage; CI gate | Existing validation engine performs tests, diff/scope and secret checks; completion binds patch digest, changed paths, command/exit evidence and failure code. |
| 5. Approval/submission | Existing gateway reused; regression coverage | Existing digest-bound approval and audited Stage 7 draft-PR tool remain the only write path. |
| 6. Observability | Implemented; CI gate | MCP pipeline status and task workspace show handoff reason, executor, attempt, worker lease, patch digest and validation evidence. |
| 7. Controlled pilot | Not run | Requires owner-configured provider/sandbox/GitHub write access and an explicitly selected real upstream task. No live upstream PR is created by this code change. |

The implementation uses the PostgreSQL job lease as the single-writer lease. Terminal job updates are fenced by worker ID and unexpired lease; a worker cancels its execution when its lease heartbeat is lost. The live pilot is a rollout acceptance gate, not a claim that a mocked test has contacted an upstream maintainer.
