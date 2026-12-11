> **Superseding status note — 8 December 2026:** The detailed audit below is a **historical source audit** with a 3 December baseline after PR #32. Its old PR-state and implementation-gap statements are not current. Since that baseline, the durable eight-stage orchestrator, setup-time submission policy, scheduled discovery/handoff, merged sandbox hardening (PRs #48/#49), merged free-first/agent-optional workspace (PR #84), Build Monitor and contribution/quality insights, and the per-user FreeLLMAPI gateway/usage-ledger/Plan-Develop routing implementation (draft PR #94) are reflected in the current source and canonical docs. PR #83 was closed without merging. The current implementation/CI evidence is in [the roadmap](../roadmap.md); live infrastructure gates are in [production readiness](../production-readiness.md). The latest observed PR #94 CI run is not green (API PostgreSQL job failed; web passed; E2E skipped), so do not treat this source update as verification. Live microVM execution, deployed worker/database recovery, production credential and egress controls, backup/restore, release/rollback, and the 5–10 genuine upstream PR acceptance exercise remain owner/live actions. No production mutation, deployment, external contribution, merge, or auto-merge is authorized by this status note.

# Implementation Audit Against the Canonical Product Architecture

**Audit date:** 3 December 2026  
**Baseline:** `main` after PR #32; follow-up setup hardening is in PR #33.  
**Purpose:** Record what is implemented in source, what is only partially implemented, and what still blocks the product's end-to-end definition of done. This is an evidence-based source audit, not a production-readiness certification.

## Executive finding

The repository has useful working foundations across the eight lifecycle stages, and it preserves the intended Next.js + FastAPI + PostgreSQL + isolated-sandbox architecture. It is **not yet a complete autonomous contribution product**.

The largest remaining gaps are:

1. The initial durable Contribution Orchestrator is now implemented in PR #34: workflow/stage records, one-stage-per-job dispatch, checkpoint progression, retry attempts, pause/resume/cancel controls, and expired worker-lease reclamation. It still needs exhaustive stage-by-stage integration, concurrency, and crash-recovery verification before it can be considered complete.
2. The setup-time submission policy is now stored on the Coding profile and consumed by the worker. Autonomous mode is intended to submit only validated PRs; review-before-submit pauses at the submission stage. This wiring still needs complete end-to-end verification and an accepted ADR-0009.
3. Full multi-agent orchestration of specialist profiles remains unimplemented. The production default remains the tested single Coding agent.
4. PR #34 adds a unique per-task submission claim with a lease, durable submission intent, exact fork-branch PR lookup, and clean recovery branches when a partial branch exists without a PR. The recovery implementation still needs failure-injection and PostgreSQL concurrency tests before it can be certified.
5. A full integration/E2E run against configured GitHub OAuth, provider credentials, sandbox service, PostgreSQL, and deployed worker remains pending.
6. The final live acceptance proof of 5–10 genuine, independently reviewable upstream PRs has not been run.

Do not mark the product complete based on route registration or component rendering alone.

## Lifecycle implementation map

| Canonical stage | Current implementation evidence | Status / remaining gap |
|---|---|---|
| Discover | `services/api/app/routes/github.py`, `routes/opportunities.py`, opportunity store and dashboard components | Search, save, filter, and pagination foundations exist. Verify real GitHub OAuth configuration and deployed behavior. |
| Understand | `routes/contexts.py`, `repo_inspector.py`, `context_store.py` | GitHub API-based pinned-commit inspection and context bundles exist. Verify bounded coverage, provenance, and failure behavior on real repositories. |
| Qualify | `qualifier.py`, called from task planning in `routes/tasks.py` | Issue status/ownership/duplicate qualification exists. It is not yet an independently persisted orchestrator stage with a resumable stage-run record. |
| Plan | `routes/tasks.py::plan_task`, `task_planner.py` | Structured bounded planning and budget accounting exist. The route performs the work synchronously; no durable stage checkpoint is created. |
| Develop | `routes/tasks.py::execute_task`, `coding_agent.py`, sandbox provider/client modules | Coding-agent adapter and isolated sandbox execution exist. The route waits for result collection synchronously. The active single-agent path now consumes the tested Coding profile for provider/model selection, fallback policy, instructions, tool ceilings, output-token/time/cost limits, and bounded planner context. Specialist profiles are not yet orchestrated as separate agents. |
| Test | `validation_engine.py`, `sandbox_manager.py`, sandbox runner/provider | Patch scope/secret checks and isolated validation exist. Independent review and complete evidence propagation still need end-to-end verification. |
| Submit PR | `github_pr_service.py`, `routes/contributions.py` | Single audited GitHub write gateway creates draft PRs. It still requires explicit per-task approval and does not yet implement ADR-0009 setup-time autonomous submission. Never auto-merge under the current product spec. |
| Track contribution | `github_pr_service.py::sync_pull_request_status`, `worker.py::_run_pr_status_sync`, contribution routes and metrics | PR/CI/maintainer state synchronization exists. Review-comment ingestion and a complete autonomous follow-up loop are not yet demonstrated. |

## Cross-cutting architecture

### Preserved foundations

- **Frontend:** Next.js 15 / React 19 in `apps/web`.
- **Backend:** FastAPI in `services/api`.
- **Persistence:** SQLAlchemy 2, Alembic, PostgreSQL.
- **Authentication:** GitHub OAuth code + PKCE, encrypted stored credentials, opaque hashed sessions, CSRF/origin checks.
- **Model integration:** provider adapters and per-user encrypted provider credentials.
- **Agent configuration:** per-user role profiles, bounded settings, tool ceilings, and metadata-only test-run history.
- **Background work:** PostgreSQL-backed queue and worker in `job_queue.py` / `worker.py`.
- **Execution isolation:** sandbox provider abstraction and Vercel Sandbox control-plane path.

No evidence currently justifies introducing Redis/Celery, LangGraph, Kafka, Kubernetes, or a second backend. Keep the existing stack.

### Setup

The workspace now has a two-step checklist:

1. GitHub authentication/authorization.
2. AI provider/model and agent-profile configuration.

The follow-up implementation must ensure that setup completion means more than fields being present: the provider must have a successful validation result, and the selected agent profile must have a successful test run performed after the latest provider validation and profile edit. Stale test runs must not keep setup green after credentials, model, or profile policy changes. The authenticated workspace must remain gated until both checks pass. The follow-up E2E fixture now creates only the GitHub identity, then exercises provider save/validation and agent save/test-run APIs against an explicitly enabled deterministic mock model transport before entering discovery.

The product's setup requirement is not a request to create additional mandatory per-contribution human steps.

### Contribution Orchestration

There is an agent-level DAG helper in `agent_orchestrator.py`; it remains distinct from the product-level Contribution Orchestrator.

PR #34 introduces `ContributionWorkflow` and `WorkflowStageRun` persistence, typed response contracts, a stage-job dispatcher, stage evidence, correlation IDs, retry attempts, pause/resume/cancel state, and expired job-lease reclamation. The worker now has a `contribution_workflow` handler that calls the existing planning, coding, validation, approval, GitHub submission, and PR tracking services stage by stage. The dashboard exposes start/progress/pause/resume controls.

This is an initial implementation slice, not yet a verified end-to-end claim. Specific risks still requiring tests include stage replay after process crashes, race-safe pause/cancel, retry reconciliation after each stage, and remote GitHub write recovery. The worker currently invokes route handlers as internal adapters; consider extracting application services once behavior is stabilized.

Required target:

- durable workflow and stage-run state;
- typed, versioned stage input/output contracts and evidence;
- validated state transitions;
- budgets for time, model tokens/cost, sandbox usage, and retries;
- idempotent job creation and external side effects;
- pause, cancellation, and safe resume after worker/process restarts;
- correlation IDs and append-only audit events;
- policy-controlled submission with a clear reason when blocked.

### GitHub submission and one-PR guarantee

The GitHub write gateway now locks the contribution task row before checking for an existing PR, the API returns the already-created PR on a replay, and the database has a unique constraint on `pull_requests.task_id`. This protects against concurrent submissions and ordinary client retries for the same task.

This is not yet proof of full external-side-effect idempotency. A failure after creating a fork/branch/PR but before the local database commit can leave remote state without a completed local record. The next hardening step must persist a submission claim/checkpoint before external writes and reconcile an existing branch/PR on retry.

The current write path still requires a patch-hash-bound `TaskApproval` and always creates a draft PR. PR #34 adds a setup-time Coding profile policy: autonomous PR submission records a policy-attributed approval only after successful validation; review-before-submit pauses until the user approves the exact patch. PR #34 adds `ContributionSubmissionAttempt` as a unique per-task claim with an 840-second lease, durable audit intent, remote PR lookup by exact fork head, and deterministic recovery branches after partial writes. A worker lease is longer than the submission lease so a crashed worker can safely reclaim the same task after expiry. This still requires failure-injection and concurrent PostgreSQL verification. The canonical product spec permanently prohibits automatic merging; maintainers decide whether to merge.

## Priority implementation sequence

1. Complete CI and regression testing for PR #34, including the new migrations and SQLite/PostgreSQL behavior.
2. Complete stage-by-stage worker integration tests for all eight stages, including retries, pause/resume/cancel races, expired leases, and process restarts.
3. Failure-inject and verify GitHub submission reconciliation for existing forks, branches, and PRs after partial remote-write failures; prove one PR per task under concurrency on PostgreSQL.
4. Verify the setup-time autonomy policy is immutable to agent instructions and is enforced at every GitHub write boundary. Keep automatic merging impossible.
5. Run full lifecycle E2E with mocked GitHub/provider/sandbox boundaries, then a separately controlled live verification run.
6. Produce the final 5–10 genuine upstream PR evidence report only after all automated checks and manual owner verification pass.
7. Keep multi-agent execution gated until quality, safety, cost, and reliability benchmarks pass.

## Verification status

- Source-level architecture audit: completed for the modules listed above.
- API lint/format and SQLite/PostgreSQL test suites: use the current PR's GitHub Actions results; do not infer success from an in-progress run.
- Web typecheck, component tests, lint, and production build: use the current PR's GitHub Actions results.
- Live GitHub OAuth, model provider, sandbox, worker, and deployed E2E: not verified by this source audit.
- Product definition of done: **not met yet**.


---

## 11 December 2026 — OSS ↔ GitHub MCP collaboration implementation audit

**Scope:** `docs/architecture/oss-mcp-collaboration.md`, implementation branch `feat/oss-mcp-handoff-implementation`. This is a source-level mapping, not a production deployment certification.

### Existing-record mapping (Phase 0)

| Contract concept | Existing implementation reused | Finding |
|---|---|---|
| Canonical task / owner / source issue | `ContributionTask`, `task_store.get_task`, `owned_by` | Existing task record carries owner, repository, issue, pinned commit, scope and budget. |
| Workflow and lifecycle | `ContributionWorkflow`, `workflow_orchestrator.py` | One canonical eight-stage workflow per task; no second state machine required. |
| Handoff and queue idempotency | `BackgroundJob.payload`, `BackgroundJob.idempotency_key` | Queue payload is durable; per-stage job key already prevents duplicate dispatch. Versioned handoff is stored in the existing JSON payload. |
| Stage attempt / checkpoint | `WorkflowStageRun` | Existing input/output/evidence JSON can hold handoff, writer-lease and completion envelopes without a new migration. |
| Writer lease | `BackgroundJob.worker_id`, `leased_until`, `renew_job_lease` | Existing atomic queue claim/heartbeat is the single-writer lease. Worker checks expiry before stage execution, cancels execution on lost heartbeat, and fences terminal updates by worker ID plus live lease. Lease provenance is recorded on the stage run. |
| Repository context and provenance | `RepoContext`, `ContributionTask.pinned_commit_sha` | Pinned SHA and repository context are available; no duplicate context store. |
| Patch / evidence | `ContributionTask.patch_metadata`, `coding_checkpoint`, `ContributionPatchArtifact`, `WorkflowStageRun.evidence` | Existing task patch/checkpoint and attachment records are reused. There is no general-purpose artifact table; this implementation does not add one. |
| Review / approval | `TaskApproval`, `review_service.approve_task_patch` | Existing approval is bound to the exact patch SHA. |
| Audit | `TaskAuditEvent` | Handoff dispatch and existing stage/approval/submission actions are auditable. |
| GitHub writes | `create_task_pull_request`, `github_pr_service`, `submit_approved_task_pr` | Existing audited Stage 7 gateway remains authoritative; draft only, no auto-merge. |
| MCP authentication and scopes | `MCPAccessToken`, `MCPBearerAuthMiddleware` | Existing per-user token, scope and owner checks are reused. |

### Gaps found and implementation decisions

1. The queue already had task/workflow/stage idempotency and a worker lease, but the handoff contract was implicit in queue payload fields. Added versioned Pydantic task/handoff/completion models and persisted them into the existing queue/stage JSON records; no migration or duplicate model was needed.
2. The coding stage called the task route directly. Added a server-side executor adapter registry and routed Develop/self-healing execution through it. Only the existing `oss_agent` sandbox executor is registered. No external coding executor has been selected or configured; MCP GitHub tools are not falsely advertised as coding executors.
3. The MCP surface could start a pipeline but did not expose the versioned handoff contract or explicit idempotency replay semantics. Added `dispatch_task` with owner scoping, contract-version validation, task-namespaced handoff IDs, conflicting replay rejection, and preserved `start_pipeline` compatibility.
4. Worker stage input did not record a handoff ID, resolved stage-run ID or queue lease provenance. Added those fields and validates task owner, repository, pinned SHA, current scope/budget, stage, handoff reason and executor before running. Lost-lease execution is cancelled and stale workers cannot mark a job complete/fail after another worker owns it.
5. Stage completion/failure did not expose a contract-bound summary. Added completion metadata to stage evidence; patch digests, changed paths, validation commands/exit codes and stable failure codes are recorded without patch bodies or prompts.
6. The task workspace already showed validation, approval and PR/CI status, but not executor ownership and handoff lineage. Added a bounded handoff history view using existing workflow stage-run records, including the handoff reason.

### Deliberately not implemented

- No arbitrary filesystem/shell MCP tool or direct MCP GitHub write path.
- No external `mcp_assisted` coding executor: an actual adapter has not been selected or provisioned. Fallback remains empty/disabled.
- No second queue, orchestration engine, database table, or migration.
- No auto-merge or relaxed approval/write-scope gate.
- No production configuration, credential, deployment or live upstream PR action.

### Verification gate

The code and regression tests are on `feat/oss-mcp-handoff-implementation`. Do not mark this audit as complete until the latest branch-head CI passes API Ruff/format, SQLite and PostgreSQL tests, web typecheck/unit/lint/build, and full-stack E2E. Added an eight-stage worker integration test that verifies the handoff and completion contracts at every stage; this test is a controlled test harness, not a live upstream pilot. A controlled live pilot remains a separate gate requiring the owner's configured GitHub permissions, AI provider, sandbox and worker. External coding-executor fallback remains an open owner decision.


### Stage executor identity correction

The handoff's executor field now identifies the actual stage service rather than labeling all eight stages as the coding agent. The server assigns `platform_discovery`, `platform_context`, `platform_qualification`, `plan_executor`, `oss_agent`, `platform_validator`, `github_submission_gateway`, and `platform_tracker` in lifecycle order. The task's `execution.implementation_owner` remains `oss_agent`; only Develop resolves a registered coding executor. Legacy v1 payloads that used `oss_agent` for every stage are normalized to the correct stage label before validation.


### Attempt and checkpoint provenance

Each stage handoff now persists the stage attempt, derived handoff reason, pinned repository-context reference and (when present) a task-scoped coding-checkpoint reference. Worker validation compares those references with current persisted task state. Legacy v1 payloads are normalized from the durable queue attempt and current server contract when fields were omitted; conflicting or additional references are rejected.


### MCP task creation

The MCP gateway now exposes `create_task` behind the explicit `tasks:write` scope. It delegates to `task_store.create_task`, enforces owner-scoped pinned context and canonical issue URL, returns a task ID/commit, and does not dispatch or write to GitHub. The personal-token default scopes remain read-only; dispatch remains a separate `workflow:run` permission.
