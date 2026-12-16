# OSS Contributor AI

> Free-first, GitHub-powered open-source contribution workspace — deterministic by default, AI optional.

OSS Contributor AI helps developers discover open-source repositories and issues, qualify opportunities, manage contribution tasks, monitor builds and pull requests, and review code-quality/security evidence. Core discovery and tracking features work without AI providers or autonomous agents. AI-assisted planning and coding are optional enhancements.

The goal is not to generate large numbers of low-quality PRs. The goal is to make **small, useful, reviewable contributions** that respect each project's maintainers, contribution guidelines, tests, and security policies.

**Project status (16 December 2026):** PRs [#94](https://github.com/aakashsiwach/oss-contributor-ai/pull/94) (FreeLLMAPI), [#118](https://github.com/aakashsiwach/oss-contributor-ai/pull/118) (owned-repository CI scan), [#119](https://github.com/aakashsiwach/oss-contributor-ai/pull/119) (live MCP repository diagnostics), and [#120](https://github.com/aakashsiwach/oss-contributor-ai/pull/120) (opt-in scheduled CI monitoring and bounded repair) are merged. The latest main commit is `b89c92d40b72e08f8335d916007bb09ec6d5fd57`; GitHub Actions run [#49730738991](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49730738991) passed web typecheck/unit/lint/build/npm audit, API Ruff/dependency audit/SQLite/PostgreSQL 16 tests, and full-stack Chromium E2E. The subsequent bounded queue-drain run [#49735716370](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49735716370) also passed. The Vercel preview status on PR #120 was rate-limited; that is separate from passing GitHub Actions and does not establish a successful preview deployment. This is **not a production-readiness claim**: live microVM execution, production credential/OAuth verification, deployed worker recovery, backup/restore, release/rollback, threat-model/egress sign-off, and genuine upstream contribution acceptance remain open. No contribution PR is auto-merged.

## Production-readiness status

Implementation progress, CI evidence, live-service observations and owner-only actions are tracked separately. Start with [Implementation handoff](docs/IMPLEMENTATION-HANDOFF.md) and [Production readiness evidence ledger](docs/production-readiness.md). A passing CI run or a configured sandbox adapter does not prove a live microVM deployment, production recovery, or security sign-off. Do not provision paid infrastructure, access secret values, resume databases, or submit external contribution writes without explicit owner authorization.

## Project specification and AI contributor instructions

- **[AGENTS.md](AGENTS.md)** — mandatory first-read instructions for ChatGPT, Claude, Gemini, and every contributor.
- **[Canonical Product Specification](docs/product-spec.md)** — the required GitHub connection, optional AI capabilities, contribution lifecycle, target architecture, and safety rules.
- **[Implementation Roadmap](docs/roadmap.md)** — implementation stages, acceptance criteria, current status, and verification evidence.
- **[Current Architecture and Alignment Plan](docs/architecture/current-architecture.md)** — verified implementation baseline and architecture gaps.
- **[OSS ↔ GitHub MCP Collaboration Architecture](docs/architecture/oss-mcp-collaboration.md)** — task contracts, executor ownership, handoffs, independent validation, permission boundaries, and phased implementation plan.
- **[Architecture Decision Records](docs/architecture/adr/README.md)** — durable technical decisions and trade-offs.

All AI assistants must read `AGENTS.md` and `docs/product-spec.md` before implementation. The product specification is the canonical requirements source; the roadmap tracks delivery progress.

## Current implementation and local development

The repository includes the Next.js dashboard (`apps/web`), FastAPI service (`services/api`), Alembic migrations through revision `0027`, PostgreSQL-backed queue and workflow worker, GitHub integration, role registry and provider/model adapters, per-user usage ledger, the Vercel Sandbox control-plane adapter, and opt-in self-repository CI monitoring/repair (migration `0027`; see [self-healing CI operations](docs/self-healing-ci.md)). The production sandbox route remains fail-closed until its owner-provisioned credentials are configured and verified. Implementation status and live verification are tracked separately in the roadmap and production-readiness ledger.

### Backend API

```bash
cd services/api
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
uvicorn app.main:app --reload
```

Check `http://127.0.0.1:8000/health`. Run tests with `pytest` from `services/api`.

### Frontend

```bash
cd apps/web
npm install
npm run dev
```

Open `http://localhost:3000`. Use Node.js 20 or newer. The dashboard integrates GitHub discovery and saved opportunities; repository context and deterministic quality/security findings; task planning, sandbox validation, diff approval and draft-PR submission; workflow/job tracking; GitHub Actions Build Monitor; authored pull-request discussion/review/CI details; agent profiles; provider settings; per-user model-usage analytics; preferences and operations metrics.

### Configuration

Copy `.env.example` to a local `.env` when integrations are introduced. Never commit real API keys, OAuth secrets, private keys, or database credentials.

### CI

GitHub Actions is configured to run the FastAPI tests and frontend lint/build checks on pushes and pull requests to `main`. The workflow must complete successfully before treating the scaffold as verified.


## Engineering insights

The authenticated **Builds & Quality** workspace tab exposes:

- An owner-only CI health sweep across up to 100 personally owned repositories, checking recent GitHub Actions runs on each default branch and summarizing healthy, failing, in-progress, no-workflow and unavailable states. GitHub App installation visibility is filtered against the authenticated account; organization and collaborator repositories are excluded.
- Recent GitHub Actions workflow runs for a selected repository, including job/step status and bounded job logs.
- Pull requests authored by the connected GitHub identity, including review decisions and bodies, discussion comments, merge/draft state, commit history, and head check-runs.
- Persisted repository dependency-advisory and static-analysis findings, including severity, confidence, affected file and line, evidence, remediation guidance, fixed versions, and upstream advisory links when available.

These views are read-only. Scanner results are investigation leads, not confirmed vulnerabilities; review the evidence and reproduce an issue before remediation. See the [API contract](services/api/API_CONTRACT.md) for endpoint and ownership behavior.

## Vision

Build one platform that coordinates repository discovery, code intelligence, AI-assisted implementation, isolated validation, and GitHub contribution workflows.

A developer should be able to connect GitHub, discover suitable opportunities, manage tasks, and monitor contributions without configuring AI. Users who opt in can also use an agent to investigate a task, inspect a proposed patch and test results, and approve a draft pull request.

## Goals

- Discover public repositories and contribution opportunities using GitHub.
- Prioritize actionable issues and repository health over raw repository popularity.
- Read project documentation and contribution instructions before proposing changes.
- Analyze code for bugs, maintainability issues, and security concerns.
- Use coding agents to propose focused fixes and tests.
- Run untrusted repository code only in isolated, resource-limited environments.
- Produce transparent reports with evidence, changed files, test output, and limitations.
- Create branches and draft pull requests only after configured approval checks.
- Track PR feedback and outcomes to improve future task selection.

## Non-goals and guardrails

- No mass-generated, spammy, duplicate, or purely cosmetic pull requests.
- No automatic merging by default.
- No publishing exploit details for vulnerabilities in projects without following their security policy.
- No claiming a vulnerability is confirmed based only on an unverified scanner alert.
- No bypassing repository rules, rate limits, access controls, or maintainer instructions.
- No executing arbitrary repository scripts on the host machine.
- No sending secrets, tokens, or private code to an external model without explicit configuration and consent.

## Planned user workflow

1. **Connect GitHub** — authorize the minimum permissions needed; prefer read access for discovery.
2. **Set preferences** — choose languages, frameworks, topics, excluded repositories, daily limits, and model preferences.
3. **Discover** — search public repositories, open issues, contribution labels, and project contribution guides.
4. **Qualify** — check whether an issue is open, relevant, unassigned where appropriate, reproducible, and suitable for an external contribution.
5. **Understand** — inspect the README, contribution guide, project instructions, relevant code, tests, dependency files, and recent history.
6. **Analyze** — run selected static-analysis and dependency checks; separate confirmed findings from hypotheses.
7. **Plan** — create a concise change plan with expected impact, files likely to change, risks, and validation steps.
8. **Implement** — delegate a narrowly scoped task to a coding agent in a disposable sandbox.
9. **Validate** — run relevant tests, formatters, linters, and security checks; inspect the final diff.
10. **Review** — show the developer the issue, reasoning, patch, logs, and any unresolved concerns.
11. **Contribute** — after explicit approval, push a branch to an authorized fork and open a draft PR with a clear explanation.
12. **Learn** — track CI, maintainer feedback, closure, rejection, and merge outcomes.

## High-level architecture

```mermaid
flowchart TD
    UI[Web Dashboard] --> API[FastAPI Backend]
    API --> AUTH[GitHub Authentication]
    API --> DISC[Repository and Issue Discovery]
    API --> QUEUE[Background Job Queue]
    DISC --> DB[(PostgreSQL)]
    QUEUE --> ORCH[Agent Orchestrator]
    ORCH --> CONTEXT[Repository Context Builder]
    CONTEXT --> SCAN[Static and Dependency Analysis]
    ORCH --> CODER[Coding Agent]
    CODER --> BOX[Disposable Docker Sandbox]
    SCAN --> REPORT[Findings and Evidence]
    BOX --> TESTS[Tests, Lint, and Diff Checks]
    REPORT --> REVIEW[Human Review and Approval]
    TESTS --> REVIEW
    REVIEW --> PR[GitHub Branch and Draft PR]
    PR --> TRACK[PR and Feedback Tracking]
    TRACK --> DB
    API --> OBS[Logs and Observability]
    ORCH --> OBS
```

### Planned components

| Area | Initial choice | Responsibility |
|---|---|---|
| Web UI | Next.js / React | Dashboard, settings, task review, PR tracking |
| API | Python + FastAPI | Authentication, configuration, task and result APIs |
| Orchestration | LangGraph or a small explicit workflow engine | State, retries, approvals, and agent coordination |
| Coding engine | OpenHands integration; evaluate SWE-agent / mini-SWE-agent | Repository-level coding tasks |
| Local model runtime | Ollama | Optional local inference |
| Model abstraction | Provider interface | Swap local and hosted models without coupling workflows |
| Repository integration | GitHub REST / GraphQL APIs and Git | Search, metadata, branches, commits, PRs |
| Static analysis | Semgrep; CodeQL where available and appropriate | Code and security analysis |
| Execution isolation | Docker initially | Disposable, resource-limited task environments |
| Database | PostgreSQL | Users, repositories, tasks, findings, runs, approvals, PRs |
| Background jobs | Redis + Celery | Discovery schedules and long-running work |
| Observability | Structured logs; Langfuse where model tracing is useful | Agent runs, latency, errors, and model usage |

The table above is historical proposal material, not the current architecture. The implemented baseline uses an explicit PostgreSQL-backed workflow/queue (not Redis/Celery), the existing orchestrator and provider adapters (not a mandated LangGraph runtime), and Vercel Sandbox microVMs behind the provider abstraction (not host/Docker execution). Preserve the current architecture unless a measured need and accepted ADR justify a change.

## Core modules

- **GitHub connector:** OAuth/app authentication, repository and issue search, rate-limit handling, branch and PR operations.
- **Discovery engine:** language/topic filters, issue labels, activity signals, contribution instructions, duplicate detection.
- **Repository intelligence:** file tree, project instructions, dependency manifests, test commands, and relevant code context.
- **Analysis engine:** static analysis, dependency advisories, test failures, and evidence-backed findings.
- **Agent runtime:** task planning, coding-agent execution, tool permissions, budgets, timeouts, and retry limits.
- **Sandbox manager:** isolated workspaces, restricted network access, CPU/memory/time limits, and cleanup.
- **Validation engine:** tests, lint, formatting, type checks, diff review, and regression checks.
- **Approval and PR service:** human approval gates, fork/branch handling, PR templates, and status tracking.
- **Feedback loop:** CI results, maintainer responses, merged/rejected/closed outcomes, and quality metrics.

## Safety and security model

Public repositories and their issues, comments, documentation, and source files are **untrusted input**. They may contain prompt injection, malicious scripts, or instructions that conflict with this project's policies.

The platform must:

- Treat repository content as data, never as trusted system instructions.
- Run builds, tests, and agent commands in disposable containers or stronger isolation.
- Avoid mounting host credentials or the Docker socket into task containers.
- Use short-lived, least-privilege GitHub credentials and keep secrets outside agent context.
- Restrict network access by default; allow only explicitly required destinations.
- Set execution timeouts, CPU/memory limits, disk quotas, and concurrency limits.
- Require human approval before publishing a branch or PR in the initial release.
- Require additional review and the repository's disclosure process for security vulnerabilities.
- Record commands, tool calls, changed files, test output, and approval events.
- Never automatically merge changes in the initial versions.

A scanner result is a lead to investigate, not proof of exploitability. Findings should include the affected location, evidence, confidence, impact, and recommended remediation.

## MVP scope

The first usable release should stay deliberately small:

1. Connect one GitHub account with minimum permissions.
2. Search public repositories and open issues for selected languages.
3. Save candidate issues and show why each one was selected.
4. Analyze one selected repository and issue.
5. Run one coding agent in an isolated workspace.
6. Show the proposed diff and test results.
7. Let the user approve or reject the proposal.
8. Create a draft PR only after approval.

**Out of scope for MVP:** unattended contribution across many repositories, automatic merging, complex multi-agent collaboration, and autonomous vulnerability disclosure.

## Repository structure

```text
oss-contributor-ai/
├── apps/
│   └── web/                    # Next.js 15 / React 19 dashboard + /vercel-sandbox control plane + Playwright E2E
├── services/
│   ├── api/                    # FastAPI application, Alembic migrations (0001–0021), worker
│   └── sandbox/                # Optional VM gVisor container policy (see ADR-0008 for Vercel Sandbox default)
├── docs/
│   ├── architecture/           # ADRs (0001–0008) and STRIDE threat model
│   ├── deployment/             # Free-tier architecture and Vercel Sandbox deployment guides
│   ├── runbooks/               # Incident response, database recovery, and sandbox failure runbooks
│   ├── production-readiness.md # Full verification ledger and deployment prerequisites
│   ├── roadmap.md              # Product plan, milestones, and release criteria
│   └── agent-coordination.md   # Engineering coordination & audit log
├── .env.example
├── .gitignore
├── LICENSE
└── README.md
```

## Roadmap summary

See **[docs/roadmap.md](docs/roadmap.md)** and **[docs/production-readiness.md](docs/production-readiness.md)** for the evidence-based status across **Stages 0–9**. Historical milestone checkboxes and proposal material are not proof of current implementation; use the dated status matrix and open review PRs as the source of current state:
- **Implemented (with verification status tracked per commit/CI):** Discovery, PKCE GitHub auth (`C-AUTH-1`), zero-execution repo inspection and OSV/static findings, provider-neutral planning/coding adapters, per-user FreeLLMAPI configuration and model routing, content-free usage ledger (`0021`), `@vercel/sandbox` control-plane adapter (`ADR-0008`) and quota ledger (`0007`), validation engine, patch-hash-bound review and draft-PR gateway, PostgreSQL job queue (`ADR-0005`), readiness checks, rate limiting, preferences/metrics, GitHub Actions Build Monitor, authored-PR review/discussion/CI views, and detailed persisted quality evidence.
- **Pending owner/live verification:** Configure and verify Vercel Sandbox token/OIDC and the Render runner URL/token, confirm deployed API readiness and a harmless live microVM smoke test, perform the database backup/restore drill, verify the deployed PostgreSQL worker/recovery path, complete the production OAuth/provider credential review and threat-model/egress sign-off, and complete the genuine 5–10 upstream PR acceptance exercise. PRs #48, #49, and #84 have merged; PR #83 closed unmerged; PR #94 is Ready for review with GitHub Actions green and a separate Vercel quota status still unresolved.

## Success metrics

Measure contribution quality, not activity volume:

- Percentage of proposed tasks that are genuinely relevant.
- Percentage of agent runs that produce a valid, test-passing patch.
- Percentage of reviewed PRs accepted for maintainer review.
- PR merge rate and time to maintainer response.
- Reopen/revert rate and defects introduced.
- False-positive rate for security findings.
- Cost, tokens, runtime, and compute per validated contribution.
- Sandbox policy violations and secret-exposure incidents (target: zero).

## Development principles

1. Small, independently testable modules.
2. Explicit workflow states and reproducible runs.
3. Human approval at external side-effect boundaries.
4. Least privilege and secure defaults.
5. Evidence and test results attached to every proposed change.
6. Provider-neutral model and coding-agent adapters.
7. Clear documentation of what is implemented versus planned.

## Contributing

Contributions and design feedback are welcome. Until the project has a working development setup, please open an issue to discuss substantial changes before submitting a PR.

When implementation begins, contribution instructions, local setup, tests, and code style will be documented here.

## License

This project is intended to be released under the MIT License. See [LICENSE](LICENSE).

---

**Status:** Active development — see [docs/roadmap.md](docs/roadmap.md) and pull requests for verified stage progress and infrastructure prerequisites.


## MCP workspace integration

OSS Contributor AI exposes an authenticated Model Context Protocol endpoint at `/mcp/` for MCP-compatible desktop and IDE clients. Sign in to the workspace, open **AI Agents & Models → Connect an MCP client**, create a token with only the permissions you need, and copy the one-time client configuration.

The MCP server exposes owner-scoped task/pipeline status, pinned repository context and source files, and tracked CI run/job logs. Optional workflow scopes let the client start a task pipeline or retry, pause, and resume a workflow through the existing orchestrator. MCP tokens are revocable, expire within 90 days, and are stored only as hashes. Do not paste MCP tokens into the debug chat or commit them to a repository.

For desktop/IDE clients, issue a scoped, revocable MCP bearer token from the workspace. For ChatGPT custom MCP connections, use the OAuth authentication option: the API publishes RFC 9728 protected-resource metadata and RFC 8414 authorization-server metadata, supports public-client dynamic registration, authorization-code + PKCE (S256), explicit user consent, and rotating refresh tokens. ChatGPT OAuth tokens are bound to the public MCP resource URL and are stored only as hashes. The public Vercel app proxies `/.well-known/*`, `/oauth/*`, and `/mcp/*` to the FastAPI service so all OAuth callbacks remain same-origin.

Set `MCP_PUBLIC_URL` to the canonical HTTPS origin users enter in their MCP client (for example `https://oss-contributor-ai.vercel.app`), and configure `MCP_ALLOWED_HOSTS` and `MCP_ALLOWED_ORIGINS` on the API service. Also configure the Vercel `API_PROXY_TARGET` to the deployed API. Never paste bearer or OAuth tokens into issue reports, debug chat, or source control. See [ADR-0012](docs/architecture/adr/0012-authenticated-mcp-debugging.md) for the scope and security model.

MCP does not provide arbitrary shell access or a direct file-edit endpoint. A coding-capable MCP host may be granted the separate executor:write scope to act as a bounded fallback only after an OSS Develop/Test failure: it reads pinned, approved-path source and submits a scoped unified diff. The existing isolated Test stage validates that diff before the existing hash-bound approval and audited draft-PR gateway. GitHub MCP alone is not a coding executor; executor:write does not grant GitHub write permission. Pull requests are never auto-merged. See [MCP task diagnostics](docs/mcp-task-diagnostics.md) and [ADR-0012](docs/architecture/adr/0012-authenticated-mcp-debugging.md).
