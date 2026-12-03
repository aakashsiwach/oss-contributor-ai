# Implementation Audit Against the Canonical Product Architecture

**Audit date:** 3 December 2026  
**Baseline:** `main` after PR #32; follow-up setup hardening is in PR #33.  
**Purpose:** Record what is implemented in source, what is only partially implemented, and what still blocks the product's end-to-end definition of done. This is an evidence-based source audit, not a production-readiness certification.

## Executive finding

The repository has useful working foundations across the eight lifecycle stages, and it preserves the intended Next.js + FastAPI + PostgreSQL + isolated-sandbox architecture. It is **not yet a complete autonomous contribution product**.

The largest missing pieces are:

1. A durable Contribution Orchestrator that owns the full eight-stage workflow, stage runs, checkpoints, retries, cancellation, policy checks, and safe resume.
2. A setup-time autonomy policy wired through provider configuration, task state transitions, the GitHub write gateway, and audit records. ADR-0009 remains proposed.
3. Full multi-agent orchestration of specialist profiles. The production default now uses the tested Coding profile as one single agent; specialist profiles remain configuration/test-run only until the multi-agent orchestrator is implemented.
4. Verified idempotency/recovery for partial GitHub write failures, not only duplicate-request serialization.
5. A full integration/E2E run against configured GitHub OAuth, provider credentials, sandbox service, database, and deployed worker.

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

There is an agent-level DAG helper in `agent_orchestrator.py`, but repository search/source inspection does not show it being wired into the contribution task lifecycle. It is not a substitute for the product-level Contribution Orchestrator.

The current task lifecycle is persisted on `ContributionTask` and its audit events. Its state machine supports cancellation and terminal failure, but has no durable `paused`/`resuming` state. The worker handles scheduled discovery, PR status sync, and retention cleanup. It does not yet drive Discover → Understand → Qualify → Plan → Develop → Test → Submit PR → Track contribution as one durable workflow.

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

The current write path also requires a patch-hash-bound `TaskApproval` and always creates a draft PR. ADR-0009 proposes replacing mandatory per-task approval with a setup-time policy choice, but remains unaccepted/unimplemented. The canonical product spec continues to prohibit automatic merging; maintainers decide whether to merge.

## Priority implementation sequence

1. Finish and verify the two-step setup gate, including provider validation and successful agent test-run status.
2. Decide/accept the setup-time submission autonomy policy and confirm the exact GitHub permission model. Do not weaken the current approval gate until this is explicit and server-enforced.
3. Build the durable Contribution Orchestrator on top of the existing PostgreSQL queue and task state, without introducing a new queue or orchestration framework by default.
4. Wire the selected agent profile, instructions, provider/model, tool ceilings, and budgets into the actual planning/development workflow. Keep single-agent mode as the production default.
5. Make GitHub submission idempotent across retries and partial remote failures, and test concurrent and replayed requests on PostgreSQL.
6. Add full lifecycle integration/E2E tests using mocked GitHub/provider/sandbox boundaries, then a separately controlled production-like verification run.
7. Keep multi-agent execution gated until quality, safety, cost, and reliability benchmarks pass.

## Verification status

- Source-level architecture audit: completed for the modules listed above.
- API lint/format and SQLite/PostgreSQL test suites: use the current PR's GitHub Actions results; do not infer success from an in-progress run.
- Web typecheck, component tests, lint, and production build: use the current PR's GitHub Actions results.
- Live GitHub OAuth, model provider, sandbox, worker, and deployed E2E: not verified by this source audit.
- Product definition of done: **not met yet**.
