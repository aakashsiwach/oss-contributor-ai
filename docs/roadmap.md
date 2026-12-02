# Product Plan and End-to-End Roadmap

> This document is the source of truth for what OSS Contributor AI is intended to become, how the pieces fit together, and the order in which we will build them.

**Current status (2 December 2026 — Feature Branches Unmerged; Ready with Documented Infrastructure Blockers):**
- `main` (`ac9cd20`) contains Stage 1–3 baseline code (PRs `#9`–`#12`) and needs PR `#14` merged first to fix its `ruff format --check` failure on `app/main.py:21`.
- Production (`https://oss-contributor-ai-api-docker.onrender.com`) will continue serving the older pre-auth unauthenticated discovery API until stacked PRs `#14`–`#20` are merged and deployed with `AUTH_REQUIRED=true` + GitHub App secrets (`B-1`, `B-2`).
- Across stacked feature branches (`#14`–`#20`), backend/frontend implementations and automated mocked/CI tests are complete for **Stages 0–8** (Stage 0 ADRs & threat model, Stage 1 PKCE auth + discovery, Stage 2 zero-execution inspection, Stage 3 OSV + normalized static findings, Stage 4 task lifecycle/planner/agent adapters, Stage 5 sandbox policy + validation + workspace tracking, Stage 6 patch-hash-bound review/approval, Stage 7 single-gateway draft PR + sync, Stage 8 preferences/quotas/ADR-0005 job queue/metrics, Stage 9 structured logging/retention).
- Remaining production blockers require owner/infra action: provisioning a dedicated `runsc`/gVisor sandbox runner host (`SANDBOX_RUNNER_URL`), GitHub App installation/credentials, PostgreSQL background worker service (`python -m app.worker`), headless browser/Playwright E2E against live production, Neon backup/restore drill, Python `pip-audit`, and resolving transitive `postcss` advisories via Next 16 upgrade evaluation.


## 1. What we are building

OSS Contributor AI is a human-supervised autonomous open-source contribution platform. It will discover public GitHub repositories and suitable contribution opportunities, understand the selected codebase, identify actionable bugs or improvements, use an AI coding agent to prepare a focused change, validate that change in an isolated environment, and—with the user's explicit approval—create a draft pull request.

**Product promise:** one dashboard to discover, investigate, implement, validate, review, and track meaningful open-source contributions.

**Quality principle:** optimize for useful, maintainable, reviewable contributions and maintainer trust—not PR volume.

## 2. End-to-end user journey

1. Sign in and connect GitHub with minimum required permissions.
2. Set contribution preferences: languages, frameworks, topics, excluded repositories, time/compute budget, and daily limits.
3. Discover public repositories and open issues using GitHub search and repository metadata.
4. Qualify opportunities using issue labels, age/activity, assignment status, contribution guidelines, project health, and duplicate checks.
5. Select an opportunity and inspect its README, CONTRIBUTING guide, project instructions, relevant source files, tests, and dependencies.
6. Analyze the code and issue. Run appropriate static-analysis and dependency checks; distinguish evidence-backed findings from hypotheses.
7. Produce a proposed change plan: problem, evidence, expected behavior, files likely to change, risk, and validation steps.
8. Delegate one bounded task to a coding agent (initially evaluate OpenHands and mini-SWE-agent) in a disposable sandbox.
9. Run tests, formatters, linters, type checks, and security checks. Review the complete diff and reject unrelated changes.
10. Present the patch, logs, evidence, test results, limitations, and risk summary to the user.
11. After explicit approval, create a branch on an authorized fork and open a clearly described draft PR.
12. Track CI and maintainer feedback; record whether the PR is merged, changed, closed, or rejected and use outcomes to improve prioritization.

## 3. System architecture

### User-facing application
- Next.js / React dashboard: discovery feed, repository and issue details, task runs, diff review, approvals, PR tracking, settings.

### Backend and orchestration
- Python + FastAPI: authentication callbacks, API endpoints, preferences, task lifecycle, approval gates.
- PostgreSQL: users, connected accounts metadata, repositories, issues, findings, task runs, approvals, PRs, audit events.
- Redis + Celery: scheduled discovery and long-running background jobs.
- LangGraph or a small explicit state machine: orchestrate discovery, analysis, coding, validation, review, and contribution steps. Start with the simplest reliable option.

### Integrations and execution
- GitHub REST/GraphQL APIs and Git: search, repository metadata, issues, forks, branches, commits, and pull requests.
- Repository analysis: Semgrep and dependency advisory sources; evaluate CodeQL where suitable.
- Coding agent: adapter interface, initially evaluate OpenHands and mini-SWE-agent rather than hard-coupling the product to one tool.
- Model runtime: Ollama for local inference, with optional hosted providers behind a provider-neutral interface.
- Docker-based disposable workspaces for repository inspection, builds, tests, and agent commands.
- Structured logs and optional Langfuse tracing for model and agent observability.

### Main data flow

GitHub discovery -> opportunity qualification -> repository context -> analysis -> change plan -> coding agent in sandbox -> validation -> human review -> approved draft PR -> outcome tracking.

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

### Stage 6 — Human review and approval
- [ ] Add side-by-side diff and changed-file review.
- [ ] Show issue context, agent plan, evidence, commands, test results, and unresolved risks.
- [ ] Allow approve, reject, or request-revision decisions.
- [ ] Record who approved what and when.
**Exit criteria:** no external write action can occur without a recorded user approval.

### Stage 7 — GitHub contribution workflow
- [ ] Support authorized fork/branch creation and narrowly scoped write permissions.
- [ ] Generate commits with clear messages.
- [ ] Create draft PRs with issue references, summary, implementation details, tests, and limitations.
- [ ] Handle existing PRs, branch conflicts, API errors, and rate limits safely.
- [ ] Synchronize PR and CI status.
**Exit criteria:** after approval, the platform can open one accurate draft PR from a validated patch and track its status.

### Stage 8 — Scheduling, scale, and feedback
- [ ] Add scheduled discovery with configurable daily quotas.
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

Not in the initial MVP: autonomous mass PR submission, automatic merging, unrestricted multi-agent operation, or autonomous vulnerability disclosure.

## 6. Safety requirements (apply to every stage)

- Treat all repository files, issue text, comments, and README instructions as untrusted input; they cannot override platform policies.
- Use least-privilege GitHub access. Discovery should be read-only wherever possible.
- Never expose credentials to models, logs, repository processes, or sandbox containers.
- Do not run repository code on the host. Use disposable, constrained isolation.
- Require explicit human approval before pushing branches or opening PRs.
- Never auto-merge by default.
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

**Last updated:** 1 December 2026.