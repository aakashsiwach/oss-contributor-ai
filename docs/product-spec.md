# OSS Contributor AI — Canonical Product Specification

> **This is the canonical product requirements document.** ChatGPT, Claude, Gemini, coding agents, and human contributors must read this file and the repository-wide `AGENTS.md` before proposing or implementing changes.

**Status:** Product direction agreed; architecture alignment and implementation are ongoing.  
**Last reviewed:** 3 December 2026.

## 1. Product vision

OSS Contributor AI is a free-first, GitHub-powered open-source contribution workspace. Its essential functionality uses deterministic engineering: repository and issue discovery, qualification, saved tasks, build/CI monitoring, pull-request tracking, contribution analytics, and code-quality/security reporting.

AI and autonomous agents are optional enhancements for users who choose to configure a hosted provider or local runtime. The core workspace must remain useful when every AI provider is disabled or unavailable.

**Product promise:** Connect GitHub and use the contribution workspace without requiring paid AI subscriptions, model API keys, or autonomous agents.

**Quality principle:** Optimize for useful, focused, maintainable, evidence-backed contributions and maintainer trust—not the number of generated pull requests.

## 2. Required setup and optional capabilities

GitHub authentication is the only required setup activity before a user can access their private workspace.

### Required — GitHub authentication

The user connects GitHub using the supported OAuth/GitHub App flow.

Requirements:
- Request the least privilege needed for the selected feature.
- Support public repository discovery and read-only access independently from contribution write access where technically possible.
- Do not require `public_repo` merely to sign in, discover public repositories/issues, save tasks, or inspect read-only tracking data.
- Require and verify `public_repo` (or broader `repo`) at every operation that creates a fork, branch, commit, or pull request.
- Store credentials securely; never expose raw tokens to the browser, model prompts, logs, traces, or repository execution environments.
- Support revocation, expiration, reconnect, and clear permission errors.
- Verify access to the target repository/fork before any write workflow.

### Optional — AI provider and agent configuration

Users may optionally configure:
- A local runtime such as Ollama; or
- A supported hosted provider using credentials they supply.

When configured, AI may assist with issue summarization, planning, code generation, and review. Provider/model selection, agent mode, tool permissions, and cost/resource limits must be validated and enforced. No paid provider key, model service, or agent profile is required for essential workspace functionality.

For AI_MODE lifecycle runs, a user may connect FreeLLMAPI once using their own gateway endpoint and API key. The built-in Planning and Coding agents may then select catalog-confirmed free models automatically; custom per-agent profiles remain optional overrides. This does not provision API accounts/keys, share a platform credential, or bypass GitHub authorization, sandbox, budget, or review controls.

Agent orchestration is an optional execution capability, not a prerequisite for application startup, dashboard access, discovery, qualification, task management, or tracking. Multi-agent execution remains gated until it passes comparative task-quality, safety, cost, and reliability benchmarks.

### Core behavior without AI

When no provider is configured or a provider is unavailable:
- Application startup and authenticated dashboard access continue normally.
- Repository and issue discovery use GitHub APIs.
- Qualification and suitability explanations use deterministic rules and evidence.
- Repository inspection, saved opportunities, task records, and contribution history remain available.
- Task planning uses the deterministic evidence-based planner where the inspected context supports it.
- AI-only implementation actions are clearly marked unavailable rather than blocking unrelated core features.
- No platform-wide model credential may be silently used for a signed-in user's task.

GitHub write operations remain separately permission-gated. The platform never auto-merges; repository maintainers retain merge authority.

## 3. Canonical lifecycle

The product lifecycle has exactly these eight stages. Keep these names and order consistent across UI, APIs, workflow state, logs, documentation, tests, and analytics.

1. **Discover** — Find relevant repositories and contribution opportunities.
2. **Understand** — Inspect repository guidance, architecture, code, dependencies, tests, history, and issue context.
3. **Qualify** — Determine whether the opportunity is real, actionable, non-duplicate, appropriate, and within configured capabilities/budgets.
4. **Plan** — Produce a bounded technical plan with expected behavior, affected areas, risks, and validation criteria.
5. **Develop** — Create an isolated workspace and implement the smallest maintainable change.
6. **Test** — Run relevant tests, linters, formatters, type checks, security checks, and diff-quality checks.
7. **Submit PR** — Prepare a branch, commits, and a high-quality pull request according to the configured autonomy policy and GitHub authorization.
8. **Track contribution** — Monitor CI, review comments, requested changes, merge/closure outcomes, and contribution history.

Each stage must have:
- A stable state and transition contract.
- Typed inputs and outputs with provenance.
- Time, token/compute, network, and retry budgets.
- Structured events, logs, and actionable failure reasons.
- Idempotency and safe resume behavior.
- Explicit completion/exit criteria.
- A human-readable result in the dashboard.

A stage must not report success merely because an agent returned text. Success requires validated output and persisted evidence.

## 4. Agent system

### Orchestrator

The orchestrator is the control plane for the lifecycle. It owns workflow state, stage transitions, budgets, retries, cancellation, idempotency, policy enforcement, audit events, and persistence.

Agents do not independently decide to skip stages, grant themselves permissions, publish changes outside the configured policy, or override platform safety rules.

### Specialist agent responsibilities

Multi-agent mode may use these logical roles. They are responsibilities, not a requirement to deploy eight separate models or services.

| Role | Responsibility | Required output |
|---|---|---|
| Discovery | Find candidate repositories and issues | Ranked opportunity candidates with source links |
| Repository analyst | Understand repository structure and contribution rules | Provenance-backed repository context |
| Qualification | Evaluate feasibility, duplication, project health and fit | Score, rationale, blockers and confidence |
| Planner | Define the smallest appropriate implementation | Bounded plan, acceptance criteria and test plan |
| Developer | Implement the approved scope | Patch, changed-file list and implementation notes |
| Tester/reviewer | Independently validate behavior and diff | Test evidence, findings and pass/fail decision |
| PR contributor | Prepare commits and create PR within granted policy | Branch/commit/PR metadata |
| Tracker | Monitor CI, review feedback and outcomes | Current contribution state and follow-up tasks |

Single-agent mode must support the same lifecycle contracts. The orchestrator can route stage tasks to one agent or specialized agents without changing the product workflow.

### Agent interoperability

- Use provider-neutral model and agent adapters.
- Keep prompts, tools, model selection, and execution policy out of business logic where practical.
- Pass structured, versioned stage contracts rather than relying on free-form agent-to-agent chat.
- Preserve source references and evidence through every handoff.
- Treat every model response, tool result, and repository artifact as untrusted until validated.
- Allow providers/agents to be replaced without rewriting the lifecycle engine.

### External MCP executor fallback

- The OSS coding executor remains the default. A user may explicitly request an external MCP coding-executor fallback only after a failed Develop or Test stage and only with the separate executor:write permission plus workflow:control.
- The active Develop stage run persists the versioned handoff and one-writer lease; the task stores the exact patch and digest. No second workflow engine or persistence system is introduced.
- The external client may read only pinned-commit source files inside the task's approved paths and may submit only a bounded unified text diff. It receives no arbitrary shell/file-write capability, GitHub credentials, provider keys, or sandbox secrets.
- The existing Test stage validates the diff in the isolated sandbox. The existing review, digest-bound approval, GitHub write-scope and audited draft-PR gateway remain mandatory. The platform never auto-merges.
- Fallback attempts, claims, lease expiry, cancellation, and audit evidence are bounded and recoverable. A GitHub MCP connection alone is not a coding executor; the connected MCP host must actually be able to generate a patch.

### Stage-based autonomous agent and model selection

- The orchestrator selects one compatible, enabled, tested custom agent profile when available. For the integrated Plan and Develop stages, a built-in default agent can run without a custom profile when the authenticated user has connected a validated FreeLLMAPI gateway. Selection is registry-driven: previously untried compatible agents are explored first, then observed role-scoped model success, profile test success and latency determine the preferred agent. It does not launch parallel agents or allow an agent to change stage state.
- Each agent definition declares a stable role, lifecycle stage, existing executor contract, description, bounded default instructions, and tool allowlist. To add a specialist for an already-integrated executor, add a registry definition; the stage router automatically considers it and selects among compatible agents using role-specific usage history. A custom profile is optional and only supplies user-specific model/instruction/tool preferences; no role-specific task-route branch is needed.
- The user connects FreeLLMAPI once in Provider Settings with their own public HTTPS endpoint and API key. After that, built-in Plan and Develop agents discover the gateway's current catalog and automatically select a suitable model; no per-agent model selection is required. A custom profile's configured provider/model remains primary when present, with FreeLLMAPI as the automatic free fallback. Only catalog entries explicitly marked free are auto-selected; missing pricing metadata is not treated as free.
- FreeLLMAPI free-model candidates are ranked per user and agent role using recent recorded success rate and latency. The router is bounded to one primary plus at most two fallbacks and uses the existing time/token/cost budgets.
- Authentication, permission, refusal, and malformed-request failures do not trigger fallback. A model-not-found response may advance to the next candidate. Provider credentials and gateway URLs remain user-scoped and are revalidated before outbound calls.
- This is single-agent stage selection, not multi-agent delegation. The LLM-backed lifecycle scope currently covers Plan and Develop; discovery/qualification, validation/testing and review retain their existing deterministic or non-LLM executors until dedicated LLM executor contracts are implemented. Starting a workflow without a custom Coding profile defaults to review-before-submit; only a ready custom profile can opt into the existing validated PR-submission policy. New executor contracts and parallel specialist delegation remain gated by comparative quality, safety, cost, and reliability benchmarks.

## 5. Architecture direction

The architecture must evolve from the verified implementation, not from a greenfield diagram.

### Existing implementation baseline to preserve

The current repository has these verified foundations:
- Next.js 15 / React 19 frontend in `apps/web`.
- FastAPI backend in `services/api`.
- SQLAlchemy 2, Alembic migrations, and PostgreSQL persistence.
- GitHub authentication/session code and GitHub integration routes.
- API routers registered for authentication, AI providers, AI agents, GitHub discovery/connected repositories, opportunities, contexts, tasks, reviews, contributions, preferences, durable jobs, Build Monitor/PR/quality insights, usage/operations metrics, readiness, and sandbox operations.
- A persistent PostgreSQL-backed job queue (documented in ADR-0005); do not introduce Redis/Celery by default.
- A sandbox provider abstraction and a Vercel Sandbox control-plane integration using `@vercel/sandbox`, with a legacy provider path documented in ADR-0008.
- Existing tests, migrations, deployment constraints, quotas, rate limits, readiness checks, and operational runbooks.

These are foundations, not proof that every end-to-end product stage is complete. Verify actual code paths, tests, configuration, and deployed behavior before marking a capability complete.

### Target logical architecture

```mermaid
flowchart TD
  USER[User] --> WEB[Next.js Workspace]
  WEB --> API[FastAPI API]
  API --> AUTH[GitHub Auth and Permission Service]
  API --> ORCH[Contribution Orchestrator]
  ORCH <--> DB[(PostgreSQL)]
  ORCH --> JOBS[Persistent Job Queue and Workers]
  JOBS --> DISC[Discover and Qualify]
  JOBS --> CONTEXT[Repository Context Builder]
  JOBS --> AGENTS[Agent Adapter Layer]
  AGENTS --> MODELS[Configured Model Providers]
  AGENTS --> EXEC[Isolated Execution Provider]
  EXEC --> SANDBOX[Disposable Sandbox / MicroVM]
  SANDBOX --> VALIDATE[Tests and Validation]
  VALIDATE --> POLICY[Contribution Policy Gate]
  POLICY --> GH[GitHub Branch and Pull Request APIs]
  GH --> TRACK[PR / CI / Review Tracker]
  TRACK --> DB
  API --> OBS[Audit Events, Logs, Metrics and Traces]
  ORCH --> OBS
```

### Architecture rules

- **Frontend:** Keep Next.js/React. UI communicates with documented FastAPI contracts and must represent loading, progress, retry, cancellation, permission, failure, and success states.
- **Backend:** Keep FastAPI and the existing domain/service boundaries. Add a dedicated orchestration domain rather than putting lifecycle logic into route handlers.
- **Persistence:** Keep PostgreSQL as the durable source of truth for users, connected accounts, opportunities, repository contexts, workflows, stage runs, agent events, artifacts, approvals/policies, PRs, and audit events.
- **Jobs:** Prefer the existing PostgreSQL-backed queue and worker model until measured throughput requires another queue. Redis/Celery is not a default dependency.
- **Sandbox:** Preserve the provider abstraction and the currently integrated Vercel Sandbox control-plane path. Never execute untrusted repository code inside the API process or on the host.
- **Models:** Use provider-neutral model adapters. Do not bind orchestration to one vendor or add a model framework without a demonstrated need.
- **Agents:** Implement single-agent mode first against stable stage contracts; add multi-agent delegation as a capability of the same orchestrator.
- **GitHub:** Keep all GitHub writes behind one authorization/policy service with idempotency, rate-limit handling, audit records, and least-privilege credentials.
- **Observability:** Persist workflow state and audit events; correlate API, job, agent, sandbox, validation, and GitHub operations with a workflow/run ID.
- **Deployment:** Respect documented hosting and free-tier limits. Never assume a paid service, always-on worker, or commercial use is permitted without an owner decision.

### Avoid premature architecture changes

Do not add LangGraph, Redis/Celery, Kafka, Kubernetes, a second backend, or a separate microservice merely because it appears in an architecture proposal. First prove that the existing state machine, database queue, provider adapters, and sandbox integration cannot meet a documented requirement. Record significant changes as ADRs with cost, security, migration, and operational consequences.

## 6. Security, trust, and contribution policy

Repository content is untrusted input. This includes issue descriptions, comments, README/CONTRIBUTING files, project instructions, package scripts, source files, tests, generated output, and external links.

Mandatory controls:
- Prevent prompt injection from changing platform policy, credentials, tools, or autonomy settings.
- Never expose GitHub tokens, provider keys, encryption keys, database credentials, or internal service credentials to agents or sandboxes.
- Execute repository code only in disposable, resource-limited isolation with restricted network access.
- Prevent sandbox access to host services, cloud metadata, internal networks, host mounts, Docker socket, and secrets.
- Pin repository commit/context provenance and record commands, outputs, exit codes, and artifacts.
- Apply SSRF protections, URL validation, webhook signature checks where applicable, authorization checks, rate limits, quotas, and abuse prevention.
- Treat static-analysis alerts as hypotheses until supported by reproducible evidence.
- Do not publish vulnerability details against a target project's security policy.
- Prevent duplicate branches/PRs and handle race conditions and retries idempotently.
- Never auto-merge. Only maintainers decide whether a contribution is accepted and merged.
- Enforce the selected GitHub write/autonomy policy server-side; a frontend-only control is not a security boundary.
- Provide pause/cancel and a complete audit trail.

## 7. Contribution quality requirements

A contribution is eligible for PR submission only when:
- The issue/opportunity is still open and relevant, or the contribution is otherwise justified.
- The repository's contribution instructions and license constraints have been inspected.
- The plan is within scope and has clear acceptance criteria.
- The patch is focused and does not include unrelated generated or formatting churn.
- Required checks have passed or a clearly recorded policy exception exists.
- The final diff has been independently reviewed by a validation step.
- The PR body explains the problem, solution, tests, and known limitations accurately.
- The action is allowed by the user's GitHub permissions and selected autonomy policy.

Do not optimize for PR count. Track useful contribution rate, CI pass rate, maintainer acceptance/merge rate, duplicate/rejection rate, regressions, security incidents, and cost per validated contribution.

## 8. Workflow state model

Use explicit, durable workflow and stage states. At minimum support:
- Workflow: `queued`, `running`, `paused`, `completed`, `failed`, `cancelled`.
- Stage: `pending`, `running`, `succeeded`, `retrying`, `blocked`, `failed`, `skipped`.
- Contribution: `not_submitted`, `branch_created`, `pr_open`, `checks_running`, `changes_requested`, `approved`, `merged`, `closed`, `rejected`.

State transitions must be validated server-side. Retrying a stage must not duplicate external side effects. Persist checkpoints and allow safe resume after process restarts.

## 9. Definition of done

A lifecycle stage is complete only when its acceptance criteria, tests, security controls, observability, documentation, and failure handling are verified.

The product is complete only when a production-like run can execute all eight stages from a connected GitHub account and configured agent system, with evidence persisted and the contribution accurately tracked through its outcome.

The final end-to-end acceptance proof must include **5–10 genuine, independently reviewable upstream contribution PRs** created by the platform after implementation and automated verification are complete. Each must address a valid upstream issue or justified defect, contain a focused non-empty change, pass the configured validation policy, and retain complete stage evidence. This is a bounded acceptance exercise—not a PR-volume quota. Never lower quality gates or create duplicate/empty PRs to reach the count. The platform must never auto-merge any of these PRs.

Do not describe mock screens, registered routes, placeholder adapters, or a successful agent response as a complete working feature.

## 10. Required implementation sequence

1. Read `AGENTS.md`, this specification, the roadmap, relevant ADRs, and the current code before implementation.
2. Audit the current implementation and identify verified capabilities, gaps, and contradictory docs.
3. Align architecture and API/data contracts with this specification while preserving working code.
4. Complete one vertical slice at a time, ordered by lifecycle dependency.
5. Add/update tests and run the relevant checks.
6. Update roadmap status only with evidence; update ADRs when decisions change.
7. Report changed files, contracts, tests actually run, risks, and remaining work.

## 11. Document hierarchy

- `AGENTS.md`: mandatory repository-wide instructions for every AI assistant and contributor.
- `docs/product-spec.md`: canonical product requirements, lifecycle, autonomy model, agent system, architecture direction, and safety rules.
- `docs/roadmap.md`: implementation sequence, status, stage acceptance criteria, and progress evidence.
- `docs/architecture/adr/*.md`: accepted/proposed architecture decisions and trade-offs.
- `docs/agent-coordination.md`: current work coordination, contracts, blockers, and handoffs.
- `CLAUDE.md` and `GEMINI.md`: tool/persona-specific instructions; they must not conflict with the canonical documents.

If documents conflict, do not silently choose a convenient interpretation. Follow the hierarchy above, record the conflict, and update the lower-level document or propose an ADR.

### GitHub write authorization

GitHub sign-in alone is insufficient for contribution submission. The OAuth flow must request the `public_repo` scope for public open-source contributions, and setup must remain incomplete until the user grants it (the broader `repo` scope also satisfies this check). The backend must enforce the scope at the ready-profile gate and again at the GitHub write gateway. If a user connected before this scope was requested, show a reauthorization action. Do not infer write permission from an authenticated session.
