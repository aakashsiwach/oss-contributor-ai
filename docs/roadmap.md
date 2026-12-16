# Product Plan and End-to-End Roadmap

> This document is the implementation roadmap: it tracks delivery stages, acceptance criteria, current status, and verification evidence. Canonical product requirements and target architecture live in [docs/product-spec.md](product-spec.md); repository-wide AI instructions live in [AGENTS.md](../AGENTS.md).

**Current status (8 December 2026 — evidence snapshot):**
- **FreeLLMAPI integration:** ADR-0010 and ADR-0011 are accepted. Provider adapter/settings, encrypted per-user gateway credentials, model catalog and completion routing, content-free usage ledger/API/dashboard, and registry-driven built-in Plan/Develop selection are implemented on `feat/freellmapi-provider-adapter`. Free model fallbacks are admitted only when the user's live catalog explicitly marks a model free; selection is scoped by user and role. Custom profiles remain optional overrides; the default contribution submission policy remains review-before-submit without a ready Coding profile. This is a source-implementation statement, not a CI or production-verification claim.
- **Latest verification on the final implementation head:** PR #94 head `60bfd7919e2c104fe96d97f27ea7ce49ac9c3561` passed GitHub Actions run [#1452](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/48009592561): web typecheck/unit tests/lint/build/npm audit; API Ruff lint/format/Python audit plus full SQLite and PostgreSQL 16 suites; and full-stack Chromium E2E through all eight contribution stages. PR #94 is now Ready for review. The separate Vercel `vercel-sandbox-default-project` status is still red due the Hobby build-rate limit (retry in 24 hours); it is not a GitHub Actions test failure and may still block merging if configured as a required status.
- **Free-first workspace:** PR #84 ([free-first, agent-optional workspace](https://github.com/aakashsiwach/oss-contributor-ai/pull/84)) merged on 6 December 2026. GitHub sign-in unlocks deterministic core workflows; `FREE_MODE` is the default and AI/provider configuration is optional. Read identity scope and explicit `public_repo` write authorization remain separate.
- Main includes PR #47 and the sandbox hardening from PR #48 (immutable trusted GitHub repository source pinning) and PR #49 (main-only Vercel Sandbox deployment restriction); PRs #48 and #49 are merged. The free-first workspace from PR #84 is also merged.
- Main commit at the latest branch-list inspection: `c12b18f118876ad6085cfdf3566d58d61828765c`. Earlier CI runs are historical evidence, not proof of the current head.
- PR #83 ([worker conflict branch review](https://github.com/aakashsiwach/oss-contributor-ai/pull/83)) was closed without merging. It is not an open review item.
- PR #94, [FreeLLMAPI provider and usage tracking](https://github.com/aakashsiwach/oss-contributor-ai/pull/94), is open and Ready for review; GitHub Actions run #1452 passes on its latest head. The separate Vercel preview status remains quota-limited.
- The implemented workspace includes the eight-stage workflow engine, setup-time submission policy, idempotent per-task submission claim/recovery, scheduled public discovery, opt-in workflow handoff, sandbox control-plane adapter, GitHub Actions Build Monitor, authored-PR activity, discussion/review feedback, and deterministic quality/security evidence. The engineering-insights UI exposes run metadata, PR state/reviews/comments/checks/commits, and finding location/evidence/confidence/remediation/advisories.
- **Not production verified:** live Vercel microVM create/execute/poll/cleanup, deployed worker crash/recovery against the live database, production OAuth/provider/runner credential wiring, database backup/restore drill, release/rollback drill, final threat-model/egress sign-off, and the 5–10 genuine upstream PR acceptance exercise. Do not infer these from source code or mocked tests.
- **Owner boundary:** no production secrets/configuration, database resume, paid upgrade, deployment, external contribution, or PR merge is authorized by this status update. See [production readiness](production-readiness.md).

### 10 December 2026 — AI workflow mode gating (branch `fix/pipeline-ai-mode-gating`; CI pending)
The dashboard reads the existing `/api/v1/ai/providers/status` contract and leaves Start/Resume/Retry visible but disabled when AI_MODE is disabled or the mode status cannot be read. The backend remains authoritative and unchanged. Regression tests cover the FREE_MODE contract and disabled actions. Verification is pending the branch CI run; this does not enable AI_MODE or configure production credentials.

### Optional MCP debugging and workflow controls — 8 December 2026

The authenticated Streamable HTTP MCP adapter is implemented on main at commit `d85b2f657a4f065846452398151ce452d60b5b6d`. It includes owner-scoped `debug_task` diagnostics, task/pipeline status, pinned repository context/source reads, tracked CI diagnostics, explicit plan recovery, and opt-in workflow controls. `debug_task` requires `tasks:read`, is read-only, and returns bounded plan/scope, stage, audit, queue, sandbox, model-usage, validation, approval, PR and synchronized-CI metadata without prompts, patch bodies or credentials.

**Current follow-up:** add a wire-level `tools/list` regression test and align the API contract/diagnostics docs so MCP clients reliably discover `debug_task`. Deployment and client-side catalogue refresh remain separate verification steps; no production environment values or deployment are changed by this code update. See [ADR-0012](architecture/adr/0012-authenticated-mcp-debugging.md).

### MCP task management — 15 December 2026 (branch `feat/mcp-task-management-crud`)

The MCP adapter now exposes `create_contribution_task` with the separate `tasks:write` and `repository:read` scopes. It verifies an open, non-PR issue with the authenticated user's GitHub identity, inspects the repository without executing code, persists a commit-pinned repository context, and creates the owner-scoped task through the existing task store. Duplicate active issue tasks and per-user daily quotas remain enforced. `list_my_tasks` now uses the shared task-store query with bounded pagination and optional state/repository filters, and reports workflow stage/status. The MCP workflow-control surface also exposes `cancel_pipeline`, which delegates to the existing owner-scoped cancellation service and does not claim idempotency for already-terminal tasks.

Regression coverage was added for task creation, user ownership, commit pinning, duplicate rejection, scope enforcement, MCP `tools/list` discovery, token scope issuance and OAuth scope discovery/consent. The branch is not yet CI-verified. No upstream repository writes, contribution workflow execution, deployment, or merge occurred.

### Evidence-based stage status (supersedes the older unchecked milestone boxes below)

| Delivery area | Implementation / CI evidence | Remaining exit evidence |
|---|---|---|
| Stage 0 — Foundation | Repository scaffold, canonical product spec, ADRs, threat model, CI, and operating instructions exist. | Re-run full threat-model/security review against the current code and verify a clean contributor setup from scratch. |
| Stage 1 — Discover + GitHub authorization | OAuth/PKCE, sessions, per-user data, permission checks, discovery, saved opportunities, and authenticated workspace E2E are implemented. | Owner GitHub App production credentials and live OAuth/write-scope verification. |
| Stage 2 — Understand | Commit-pinned GitHub API repository inspection and provenance-backed context bundle are implemented and exercised in tests/E2E. | Verify against a representative matrix of live repositories and edge cases. |
| Stage 3 — Qualify / analysis | Qualification, duplicate/competing-PR checks, OSV/dependency and static-analysis finding flows are implemented. | Evidence quality and coverage review across real repositories; confirm false-positive handling. |
| Stage 4 — Plan / Develop | Provider-neutral adapters, bounded planner/coding execution, FreeLLMAPI per-user routing and usage accounting are implemented on PR #94. | Verify current PR CI, exercise a user-configured gateway, and run a representative task-quality benchmark. Multi-agent remains gated, not production-ready. |
| Stage 5 — Test / sandbox | Validation engine, sandbox policy, Vercel adapter contract tests, quotas, and fail-closed readiness behavior are implemented. | Owner-configured live Vercel microVM create/run/poll/cleanup smoke test and hostile-repository isolation review. |
| Stage 6 — Authorization | Patch-digest-bound review approval and setup-time autonomous submission policy are implemented in the workflow path. | Failure-injection and concurrency proof that policy cannot be bypassed at any write boundary. |
| Stage 7 — Submit PR / Track | Audited GitHub write gateway, per-task submission claim, remote PR reconciliation, draft PR creation, PR/CI sync, and the Builds & Quality UI for authored PR discussion/reviews/checks are implemented. | Live GitHub write-scope verification and external-side-effect recovery proof under injected failures. |
| Stage 8 — Scheduling / feedback | UTC scheduled discovery, bounded candidate qualification, separate default-off workflow handoff, and PostgreSQL idempotency are implemented; PR #47 E2E passes. | Live deployed worker/cron execution, lease-expiry recovery, and observability over a real schedule interval. |
| Stage 9 — Production / community | Runbooks, docs, CI, quotas, readiness probes, deployment guardrails, and the main-only sandbox build policy (PR #49) are merged. | Production secrets, live sandbox, backup/restore drill, threat-model/egress sign-off, release/rollback drill, and 5–10 genuine upstream PR proof. |

The milestone checkboxes in Sections 4 and 9 preserve the original planning history. Use this dated evidence matrix—not stale checkbox state—as the current implementation/verification summary. A stage is not production-complete until its remaining exit evidence is closed.


### 8 December 2026 — implementation reconciliation

- The free-first Phase 1 work is merged in PR #84; do not describe it as an open review branch.
- PR #83 is closed unmerged. PRs #48 and #49 are merged. PR #94 is open and Ready for review; GitHub Actions is green, with only the external Vercel build-quota status outstanding.
- The **Builds & Quality** tab is mounted in the workspace navigation. Its dashboard consumes the existing insights API and now renders build run metadata, job/step/log details, authored PR state, submitted review bodies, discussion and inline review comments (file/line/diff), head checks, commits, and persisted quality finding evidence/remediation. Insights routes always require a signed-in user and scope build snapshots and quality evidence to that user's ID, even when the legacy shared-opportunity `AUTH_REQUIRED` mode is disabled. Build history loads only on explicit repository submission, not on each keystroke.
- The FreeLLMAPI integration is per-user, encrypted, and uses public HTTPS `/v1` endpoints with endpoint validation. Built-in Plan/Develop selection is registry-driven and uses role-specific user-owned usage history; this is not an assertion that all seven agent roles or every lifecycle stage has an LLM executor.
- This snapshot reflects source implementation and the passing GitHub Actions run #1452 on PR #94. It does not certify production readiness. Do not perform production configuration, paid upgrades, deployment, database resume, or PR merge without separate owner authorization.


## 1. What we are building

OSS Contributor AI is a free-first, GitHub-powered open-source contribution workspace. GitHub sign-in unlocks deterministic repository/issue discovery, qualification, saved tasks, build/CI monitoring, PR tracking, contribution analytics, and code-quality/security reporting. AI provider and agent configuration are optional enhancements for users who want AI-assisted planning and implementation.

**Product promise:** one dashboard for essential contribution discovery and tracking without paid AI subscriptions, model API keys, or autonomous agents.

**Quality principle:** optimize for useful, maintainable, reviewable contributions and maintainer trust—not PR volume.

## 2. End-to-end product lifecycle

GitHub authentication is the only required setup activity for the core workspace. Initial sign-in requests identity scope only; public repository write scope is requested separately when the user chooses to enable contribution writes.

AI provider and agent configuration is optional. In FREE_MODE, deterministic discovery, qualification, task management, and tracking remain available without provider credentials. AI_MODE enables optional provider-backed planning and agent workflows. Agent-driven automatic handoff is activated in AI_MODE after the user has either connected a validated FreeLLMAPI gateway for the built-in Plan/Develop agents or configured a ready custom agent, and granted the required GitHub write permission. Without a custom Coding profile, workflow submission defaults to review-before-submit.

The canonical lifecycle and its monitoring, pause, cancellation, review, sandbox, and approval controls remain available according to the enabled capabilities.

The eight canonical stages (use these exact names and order across the product):

1. **Discover** — find relevant repositories and contribution opportunities.
2. **Understand** — inspect repository instructions, architecture, code, dependencies, tests, history, and issue context.
3. **Qualify** — assess feasibility, duplication, project health, suitability, confidence, and budgets.
4. **Plan** — generate a bounded technical plan, acceptance criteria, risks, and validation plan.
5. **Develop** — implement the smallest maintainable change in an isolated workspace.
6. **Test** — run relevant tests, lint, formatting, type checks, security checks, and diff validation.
7. **Submit PR** — create a branch and pull request under the configured GitHub permissions and autonomy policy.
8. **Track contribution** — monitor CI, maintainer feedback, requested changes, and merge/closure outcomes.

The numbered implementation stages below are delivery milestones, not a competing product lifecycle. Map every implementation task to one or more of these eight stages.

## 3. System architecture

The architecture baseline and alignment decisions are maintained in [docs/architecture/current-architecture.md](architecture/current-architecture.md), with the complete target architecture in [docs/product-spec.md](product-spec.md).

Preserve the existing Next.js 15 / React 19 frontend, FastAPI backend, SQLAlchemy/Alembic/PostgreSQL persistence, GitHub integration, PostgreSQL-backed job queue, agent/provider adapters, and sandbox provider abstraction. The current Vercel Sandbox control-plane integration is documented in [ADR-0008](architecture/adr/0008-vercel-sandbox-control-plane.md).

The key architectural goal is a durable **Contribution Orchestrator** that coordinates the eight lifecycle stages, stage contracts, checkpoints, retries, budgets, cancellation, idempotency, policy enforcement, audit events, and safe resume. Single-agent execution is the first reliable mode; multi-agent delegation must use the same orchestrator and typed stage contracts.

Do not introduce Redis/Celery, LangGraph, Kafka, Kubernetes, a second backend, or additional microservices without measured need and an accepted architecture decision record. Never execute untrusted repository code in the API process or on the host. Never auto-merge pull requests; maintainers retain merge authority.

## 4. Implementation stages and exit criteria

### Stage 0 — Product foundation and engineering decisions
- [x] Create public repository and initial README.
- [x] Add MIT license and Python/Node `.gitignore`.
- [ ] Agree on MVP scope, supported languages, and contribution quality rules.
- [ ] Write architecture decision records and a threat model.
- [x] Add the initial monorepo-style frontend/backend scaffold, environment template, Dockerfile, and CI workflow (workflow execution still needs verification).
**Exit criteria:** a reviewed scope, architecture, security model, reproducible development setup, and passing CI. The scaffold is committed; the stage remains in progress until CI passes and the threat model is documented.

### Stage 1 — GitHub connection and opportunity discovery (first working milestone)
- [x] Create FastAPI service and basic health endpoint.
- [ ] Implement GitHub authentication using least-privilege scopes; do not store raw tokens in logs or agent prompts.
- [x] Search public repositories by language, topic, and activity.
- [x] Search open issues with labels such as good first issue, help wanted, and bug.
- [x] Normalize and persist repository and issue metadata.
- [x] Add filters, pagination, rate-limit handling, and duplicate suppression.
- [x] Build a basic dashboard to browse and save opportunities.
**Current status:** Public repository and open-issue search, validated structured filter params, pagination, `429` rate-limit countdown/handling, PostgreSQL saved-opportunity persistence (`GET`/`POST`/`DELETE /api/v1/opportunities`), two-step delete confirmation, and toast notifications are merged on `main` (#9). GitHub App authentication (blocked on GitHub App registration/secrets) remains pending.

**Exit criteria:** a user can connect GitHub, search and filter public opportunities, save an issue, and revisit it. No AI code changes or PR creation in this stage.

### Stage 2 — Repository inspection and context
- [ ] Safely clone or fetch a selected repository at a pinned commit.
- [ ] Detect language, framework, package manager, dependency manifests, and likely test commands.
- [ ] Read README, CONTRIBUTING, license, and repository-specific agent instructions as untrusted project content.
- [ ] Build a bounded context package containing relevant files and issue details.
- [ ] Record source commit and context provenance for reproducibility.
**Exit criteria:** the platform can explain the repository structure and produce a traceable context bundle for one selected issue.

### Stage 3 — Code and dependency analysis
- [ ] Integrate Semgrep with explicit rule configuration.
- [ ] Evaluate dependency vulnerability checks and CodeQL integration.
- [ ] Normalize findings with file/line, evidence, severity, confidence, and remediation guidance.
- [ ] Deduplicate findings and distinguish scanner alerts from confirmed defects.
- [ ] Show analysis results in the dashboard.
**Exit criteria:** analysis results are reproducible, evidence-backed, and clearly qualified; no automated public vulnerability disclosure.

### Stage 4 — AI task planning and coding-agent integration
- [ ] Define a provider-neutral model interface and agent adapter.
- [ ] Evaluate OpenHands and mini-SWE-agent on a small benchmark of real issues.
- [ ] Generate a bounded implementation plan before code execution.
- [ ] Run one coding task at a time in a disposable workspace.
- [ ] Enforce command, time, token/compute, and concurrency budgets.
- [ ] Persist agent events, tool calls, errors, and generated diffs.
**Exit criteria:** an agent can attempt one selected issue and return a reviewable patch without access to host secrets or unrestricted host resources.

### Stage 5 — Sandbox hardening and automated validation
- [ ] Build disposable Docker execution images and workspace lifecycle management.
- [ ] Apply CPU, memory, disk, time, and process limits.
- [ ] Restrict network access and prevent access to host credentials and Docker socket.
- [ ] Run relevant tests, lint, formatting, type checks, and security checks.
- [ ] Capture full logs, exit codes, test summaries, and changed-file lists.
- [ ] Reject patches with unrelated changes or failed mandatory checks unless explicitly waived by the reviewer.
**Exit criteria:** untrusted code runs in constrained isolation and each proposed patch has an auditable validation report.

### Stage 6 — Validation evidence and submission authorization
- [ ] Persist independent validation evidence, changed-file scope, security findings, test results, and unresolved risks.
- [ ] Offer optional side-by-side human review with approve, reject, and request-revision decisions.
- [ ] Enforce the selected setup-time autonomy policy on the server: review-before-submit or autonomous PR submission after all policy gates pass.
- [ ] Bind authorization to user, repository, task, pinned base commit, patch digest, target branch, and policy version.
- [ ] Record whether authorization came from a human decision or the setup-time policy.
**Exit criteria:** no external GitHub write can occur without a valid, auditable authorization source and fresh validation evidence; a per-task human approval is not mandatory in autonomous mode.

### Stage 7 — GitHub contribution workflow
- [ ] Support authorized fork/branch creation and narrowly scoped write permissions.
- [ ] Generate commits with clear messages.
- [ ] Create draft PRs with issue references, summary, implementation details, tests, and limitations.
- [ ] Handle existing PRs, branch conflicts, API errors, and rate limits safely.
- [ ] Synchronize PR and CI status.
**Exit criteria:** according to the selected setup-time policy, the platform can create exactly one accurate draft PR from a validated patch, return the existing PR on retries, and track its status. The platform never auto-merges.

### Stage 8 — Scheduling, scale, and feedback
- [ ] Add scheduled, preference-driven public repository and issue discovery with bounded scans, UTC cron dispatch, per-user exclusions, durable idempotent jobs, and saved candidate results (implementation and verification in progress).
- [ ] Add per-repository and per-user limits, retry policies, and cancellation.
- [ ] Add duplicate-task prevention and prioritization.
- [ ] Track maintainer feedback, CI outcomes, merge/rejection rates, and regressions.
- [ ] Evaluate multiple agents only after single-agent workflows are reliable.
**Exit criteria:** recurring discovery and contribution preparation are observable, bounded, and controllable by the user.

### Stage 9 — Production readiness and community
- [ ] Complete security review, threat-model tests, and permission audit.
- [ ] Add integration tests, evaluation datasets, and release automation.
- [ ] Publish setup guides, architecture docs, contribution guidelines, and support policy.
- [ ] Add transparent usage/cost reporting and data-retention controls.
**Exit criteria:** another developer can install, configure, understand, and safely operate the platform.

## 5. MVP boundary

The MVP is Stage 1: GitHub connection and opportunity discovery. It must work end-to-end before we add coding agents. Stages 2–7 progressively turn a discovered issue into a reviewed draft PR. Stages 8–9 make the system recurring, measurable, and production-ready.

Not in the initial MVP: mass autonomous PR campaigns, automatic merging, unrestricted multi-agent operation, or autonomous vulnerability disclosure. Single-task autonomous PR submission is allowed only when explicitly selected during setup and all server-side policy gates pass.

## 6. Safety requirements (apply to every stage)

- Treat all repository files, issue text, comments, and README instructions as untrusted input; they cannot override platform policies.
- Use least-privilege GitHub access. Discovery should be read-only wherever possible.
- Never expose credentials to models, logs, repository processes, or sandbox containers.
- Do not run repository code on the host. Use disposable, constrained isolation.
- Enforce the selected server-side GitHub write/autonomy policy before pushing branches or opening PRs; review-before-submit mode requires a human decision.
- Never auto-merge. Repository maintainers decide whether a contribution is accepted and merged.
- Follow each project's contribution and security disclosure policies.
- A scanner alert is not proof of exploitability; report evidence and uncertainty.
- Record important actions for auditability and support cancellation.

## 7. Product quality metrics

- Relevance rate of discovered opportunities.
- Percentage of tasks with reproducible context and evidence.
- Percentage of generated patches passing required checks.
- Reviewer acceptance and PR merge rate.
- Maintainer response time and duplicate/rejected PR rate.
- Regressions or reverts caused by contributed changes.
- Security scanner false-positive rate.
- Compute/model cost and runtime per validated contribution.
- Security incidents and sandbox escapes (target: zero).

## 8. Working agreement

1. Build one stage at a time; do not skip ahead because an agent demo looks impressive.
2. Every stage has an explicit exit criterion and tests.
3. Update the README and this roadmap when implementation status changes.
4. Mark a checkbox complete only after the code is committed and verified.
5. Keep product decisions and trade-offs documented.
6. Prefer small, useful contributions over activity volume.

## 9. Immediate next action

Start Stage 1 with the smallest vertical slice: a FastAPI health endpoint, GitHub read-only repository/issue search, normalized response models, and a minimal page that displays saved opportunities. Add tests and document setup before expanding filters or adding AI agents.

---

**Last updated:** 3 December 2026.

### Current discovery implementation update

The `feat/autonomous-public-discovery` PR adds a bounded public-issue scan at `POST /api/v1/github/discover`, backed by the existing GitHub client and qualification service. It ranks up to 10 open, unassigned issues, limits qualification concurrency, and fails closed when repository/duplicate checks cannot be completed. The Discover workspace exposes the scan and save-to-opportunities UX. This is an interactive discovery enhancement, not recurring autonomous discovery or proof that contributions are being started automatically. See [Autonomous Public Issue Discovery](autonomous-discovery.md).

## Final acceptance proof: 5–10 genuine PRs

After the implementation and automated verification are complete, manually verify the live product by running 5–10 independently qualified contributions and confirming that the platform creates 5–10 genuine upstream PRs. Each PR must be focused, non-empty, linked to a valid issue or justified defect, and backed by the complete eight-stage evidence bundle in [the acceptance checklist](acceptance/5-10-genuine-pr-proof.md). This is a bounded validation exercise, not a volume target. Stop if quality gates fail. The platform never auto-merges.


### Public discovery → workflow handoff (3 December 2026)

The Discover panel can now queue a bounded, user-scoped handoff through `POST /api/v1/jobs/discovery`. The PostgreSQL worker re-qualifies selected candidates, rechecks issue state/assignment, applies repository exclusions and task quotas, persists the opportunity and commit-pinned repository context, creates one deduplicated task, and starts the existing eight-stage workflow under the user's Coding-agent submission policy. This remains a user-triggered bounded queue action; recurring schedule dispatch and production end-to-end proof remain open.


### Autonomous public-repository discovery — implementation slice

The first autonomous discovery slice uses the existing PostgreSQL worker and saved
opportunity store. A user's enabled UTC cron schedule queues a bounded
autonomous_discovery job. The worker searches public repositories by configured
languages/topics, samples open unassigned issues, reuses qualification and competing
PR checks, and saves ranked candidate summaries. When the separate `autonomous_workflow_enabled` preference is explicitly enabled (default: off), the worker selects at most one highest-scoring `contribute` candidate and enqueues a separate idempotent `scheduled_discovery` handoff job. That job re-qualifies the exact issue, applies repository exclusions and daily quotas, persists commit-pinned context, creates one deduplicated task, and starts the existing eight-stage workflow using the user's configured submission policy. Existing discovery schedules do not implicitly opt users into coding workflows. The Operations panel reports the queued handoff. The discovery job itself does not create branches, commits, or PRs, and the platform never auto-merges. Keep Stage 8 verification in progress until API/web/E2E CI and a live PostgreSQL worker smoke test pass.


### ChatGPT MCP OAuth interoperability — implementation branch (8 December 2026)

The follow-up branch `feature/chatgpt-mcp-oauth` addresses the custom ChatGPT MCP setup screen's OAuth discovery failure. The deployed bearer-token-only implementation did not publish protected-resource or authorization-server metadata. The feature branch adds RFC 9728/RFC 8414 discovery, RFC 7591 public client registration, authorization-code + PKCE S256, GitHub-session continuation with explicit consent, audience-bound hashed access tokens, and rotating refresh tokens. It preserves existing scoped bearer tokens for Cursor/Claude and uses the existing FastAPI service and database.

The Next.js proxy forwards `/.well-known/*` and `/oauth/*` to FastAPI. Migration `0023` stores OAuth client registrations, short-lived one-use authorization code hashes, resource audience, and refresh-token hashes. Regression tests are added for discovery, registration, PKCE, consent, token exchange, refresh rotation, and login continuation.

**Status:** source implementation and tests added on the feature branch; CI and live ChatGPT handshake are pending. No production deployment or environment change was performed. Do not mark ChatGPT MCP as connected/production verified until the public metadata endpoints return the expected documents and the ChatGPT client completes OAuth and MCP tool discovery.

## OSS ↔ GitHub MCP collaboration integration (implementation in progress)

Design: [OSS and GitHub MCP collaboration architecture](architecture/oss-mcp-collaboration.md). Implementation is on branch feat/oss-mcp-executor-handoff and reuses the existing eight-stage lifecycle, PostgreSQL-backed orchestrator, WorkflowStageRun evidence, task patch metadata, sandbox, approval service and audited PR gateway. No new table, migration, queue, service, or state machine is introduced.

### Completed source slices (CI still required)

- [x] Phase 0 — contract audit: existing task/workflow/stage-run/artifact/approval records and MCP authorization were inspected. WorkflowStageRun evidence/output_data stores the handoff, task.patch_metadata stores the diff/digest, and existing services cover validation, approval and submission.
- [x] Phase 1 — versioned handoff contract: Pydantic v1 contract and patch request schemas; idempotency key, pinned SHA, allowed/protected paths, validation commands and artifact reference are persisted in existing records.
- [x] Phase 2 — executor adapter: OSS remains default; owner-requested MCP fallback is allowed only after failed Develop/Test. One active token lease, bounded claims/fallback attempts, expiry, cancellation and idempotent patch completion are implemented.
- [x] Phase 3 — MCP integration: executor:write scope added to personal tokens and OAuth; five tools expose fallback request, contract read, claim, complete and fail. Source reads continue through pinned-commit path-scoped tools.
- [x] Phase 4 — independent validation path: accepted diff is path/protected-file checked and secret-scanned before persistence; the existing Test stage runs the patch in the isolated sandbox.
- [x] Phase 5 — approval/submission reuse: existing tasks:approve and github:write tools, digest-bound approval and audited draft-only Stage 7 gateway remain authoritative; no direct MCP GitHub write bypass is added.
- [x] Phase 6 — observability source slice: pipeline status includes handoff metadata; workflow UI shows executor state, fallback/claim attempts, lease deadline and sanitized reason; audit events record handoff lifecycle.
- [ ] Phase 7 — controlled pilot: run the real fallback path on a test repository, pass sandbox validation, approve the exact digest, submit a draft PR through the existing gateway, and track CI/review.

### Verification still required

- [ ] Run API handoff and MCP tool-discovery tests, full API SQLite/PostgreSQL suites, Ruff lint/format, web typecheck/unit/lint/build, and GitHub Actions on the latest branch head.
- [ ] Verify PostgreSQL concurrent claim contention, stale lease recovery, worker-supervisor expiry, cancellation, cross-user denial, malformed/out-of-scope diff, secret detection, exact-patch idempotency and duplicate submission.
- [ ] Verify live MCP tool discovery and that personal-token/OAuth scope selection works after deployment.
- [ ] Complete one controlled end-to-end pilot using an actual coding-capable MCP host. GitHub MCP alone is not a coding executor.
- [ ] Keep the broader genuine upstream contribution acceptance exercise separate; never create duplicate/low-quality PRs to satisfy a count.

**Current status:** source implementation and regression tests are committed on the feature branch. CI, PostgreSQL concurrency verification, live MCP discovery, deployed behavior, and the controlled draft-PR pilot are not yet verified. Do not mark the integration complete until those gates have evidence. No deployment, production secret/configuration change, merge, or auto-merge was performed.


### 16 December 2026 — self-repository CI monitoring and bounded repair (branch `feat/self-healing-ci-monitoring`; IMPLEMENTATION IN PROGRESS)

- PR #118 (owned-repository CI health scan) and PR #119 (live MCP repository diagnostics) are merged on `main` and form the monitoring baseline.
- New opt-in preference contract and migration `0027` add CI monitoring, repair enablement and a bounded UTC cron schedule (default `30 17 * * *`, 11:00 PM IST). Both flags default off.
- The existing PostgreSQL worker and GitHub Actions worker-tick now dispatch idempotent owner-scoped CI scan jobs. The scan checks up to 100 personally owned repositories, five recent default-branch runs each, and uses bounded concurrency. It reuses `github_build_runs` persistence.
- Failed jobs are classified from redacted, bounded logs. Only code/test and dependency failures are eligible for repair; transient, permission/workflow and unknown failures remain diagnostic-only.
- Opted-in repair creates a pinned repository-level task and starts the existing contribution workflow. Discover revalidates the failed run and latest default-branch commit; Qualify rejects non-actionable categories. Existing sandbox, provider, patch validation, approval and audited draft-PR gateway remain in force. CI-generated repairs use `review_before_submit`; no auto-merge or direct GitHub write path.
- Operations Preferences exposes monitor/repair opt-ins and schedule; job results show scan counts and repair task links. MCP adds `get_ci_monitor_status` (`ci:read`) and `trigger_ci_health_scan` (`workflow:run`).
- Regression tests added for cron dispatch/idempotency, owner-scoped worker dispatch, repair-task creation/idempotency and MCP tool discovery. Documentation and ADR-0013 added.
- **Not yet verified:** no tests, Ruff, web typecheck/lint/build, E2E or GitHub Actions have been run on this branch yet. Run the complete suite only after implementation freeze, then fix all failures on this same branch before creating the single review PR.
- **Not done:** no PR opened, merge, deployment, production configuration/secret changes, or live repair execution.
