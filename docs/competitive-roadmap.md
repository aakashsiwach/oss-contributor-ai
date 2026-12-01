# Competitive Advancement Roadmap & Prioritization — OSS Contributor AI

**Date:** 2 December 2026  
**Companion docs:** [docs/competitive-analysis.md](competitive-analysis.md), [docs/roadmap.md](roadmap.md), [docs/agent-coordination.md](agent-coordination.md)

---

## 1. Priority Tiers

- **P0 — Critical product gaps & security foundations:** Required for trust, safety, or core Stage 0–2 viability.
- **P1 — High-value competitive capabilities:** Directly differentiates OSS Contributor AI from raw GitHub search, discovery boards, and "AI slop" coding bots.
- **P2 — Advanced capabilities & lifecycle completion:** Completes Stages 4–7 (bounded agent execution, isolated sandbox validation, diff approval, draft PR & CI tracking).
- **P3 — Experimental / future scale:** High-leverage scale and intelligence enhancements (Stages 8–9+).

---

## 2. Prioritized Feature Evaluation Matrix

### P0: Critical Product Gaps & Security Improvements

#### `P0-1`: GitHub App OAuth Sign-In & Per-User Opportunity Ownership (`Stage 1`, `C-AUTH-1`)
- **User problem:** Production saved opportunities are currently shared globally and publicly writable without authentication (Threat T1).
- **Competitor / market evidence:** All production platforms (Copilot, Devin, CodeRabbit, Snyk) enforce authenticated per-user/org boundaries with fine-grained GitHub App permissions.
- **Expected user value:** Private saved lists, higher per-user GitHub API rate limits, auditability, foundation for Stage 7 fork/PR flows.
- **Technical feasibility:** High — backend architecture (`services/api/docs/AUTH_ASSESSMENT.md`) and ADR-0003 are already specified.
- **Implementation complexity:** Medium (GitHub App PKCE flow, Fernet token encryption, server sessions, Next.js rewrite proxy for `SameSite=Lax` cookies).
- **Infrastructure & operational cost:** Minimal (3 Postgres tables; no new paid services).
- **Security & privacy implications:** Resolves T1, T2, T3, T4; tokens stay server-side encrypted; CSRF header + `HttpOnly; SameSite=Lax` cookies.
- **Dependencies & prerequisites:** **Blocked on Supervisor (`B-2`)** — GitHub App registration + `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `TOKEN_ENCRYPTION_KEY`, and `.env.example` approval.
- **Acceptance criteria:** Unauthenticated `/api/v1/opportunities` returns `401` when `AUTH_REQUIRED=true`; authenticated users only see/modify their own saved opportunities; zero tokens exposed to browser/logs.

#### `P0-2`: Stage 0 Security Architecture & Full Test Gate in CI (`Stage 0`)
- **User problem:** Threat model, ADRs, and frontend unit tests (`npm test`) are not yet enforced on `main` CI.
- **Competitor / market evidence:** Enterprise-grade OSS platforms (OpenHands, Sourcegraph) gate PRs on automated unit/lint/security checks.
- **Expected user value:** Prevents regressions in client/API error handling, filter validation, and safety invariants.
- **Technical feasibility:** High (`.github/workflows/ci.yml` `web` job currently runs `npm run lint` and `npm run build` on Node 20; upgrading `web` job to Node 22+ enables `npm test` natively).
- **Implementation complexity:** Low.
- **Infrastructure & operational cost:** Zero extra cost (uses existing GitHub Actions minutes).
- **Security & privacy implications:** Enforces `no-subprocess` inspection invariant and strict client/API contract validation.
- **Dependencies & prerequisites:** None for `web` `npm test` CI step (**implementing in this milestone**); Stage 0 ADR/threat-model PR awaits merge of Claude's `feature/stage-0-architecture-security`.
- **Acceptance criteria:** CI runs `npm test`, `npm run lint`, and `npm run build` cleanly on every PR.

#### `P0-3`: Zero-Execution Repository Inspection & Context Bundle (`Stage 2`, `ADR-0004`, `C-REPO-1` / `C-CTX-1`)
- **User problem:** Discovery links currently drop contributors onto raw GitHub pages without explaining repository structure, stack, `CONTRIBUTING.md`, or test commands—forcing risky local clones just to understand a project.
- **Competitor / market evidence:** Aider's Repo Map, Devin's DeepWiki, and Sourcegraph prove structured repository context is essential before editing; Good First Issue / CodeTriage fail because they provide zero context.
- **Expected user value:** Instant, safe, reproducible repository understanding at a pinned commit SHA in one dashboard.
- **Technical feasibility:** High — GitHub REST API (`/repos/{o}/{r}`, `/git/trees/{sha}?recursive=1`, `/contents/{path}`) requires zero local `git clone` or subprocesses.
- **Implementation complexity:** Medium-High (pinned SHA resolver, path-traversal-safe tree walker, manifest parsers for Python/JS/TS/Go/Rust, Postgres table + Alembic migration, safe plain-text Context UI).
- **Infrastructure & operational cost:** Low (bounded GitHub REST calls + small JSON/text columns in existing PostgreSQL).
- **Security & privacy implications:** Strict SSRF allowlisting (owner/repo only, T9), **zero subprocesses** on API host (T10), path sanitization, byte caps, and explicit **untrusted-content warnings** on `README`/`CONTRIBUTING`/`AGENTS.md` (T13) with safe plain-text rendering in React (no `dangerouslySetInnerHTML`).
- **Dependencies & prerequisites:** Existing `GITHUB_API_URL` / `GITHUB_TOKEN` + PostgreSQL (`DATABASE_URL`).
- **Acceptance criteria:** Inspects any valid public GitHub repo at a pinned `commit_sha`, detects stack/package managers/test commands/CI workflows, surfaces untrusted docs + structural repo map, persists context bundles in DB, enforces `no subprocess` in tests, and provides loading/cancel/error/retry UI (**implementing in this milestone**).

---

### P1: High-Value Competitive Capabilities

#### `P1-1`: Pre-Contribution Opportunity Qualification & Anti-Slop Readiness Engine (`Stage 1+`)
- **User problem:** Contributors waste hours on issues that are already claimed, have an open competing PR, sit in archived/unlicensed repos, or lack maintainer responsiveness—driving the OSS "AI slop PR" problem.
- **Competitor / market evidence:** Good First Issue, CodeTriage, and Algora fail on stale/claimed/mislabelled issues; GitHub Copilot coding agent surfaces triage rationale/confidence.
- **Expected user value:** Transparent `Ready` / `Caution` / `Avoid` readiness score (`0–100`) with verifiable signals before investing time or compute.
- **Technical feasibility:** High — uses GitHub REST API (`repos/{o}/{r}`, `issues/{n}`, `community/profile`, and `search/issues?q=repo:{o}/{r}+is:pr+is:open+{n}`) with zero execution.
- **Implementation complexity:** Medium (deterministic scoring engine + rate-limit-safe partial fallback + frontend Qualification card/drawer).
- **Infrastructure & operational cost:** Low (3–4 lightweight GitHub REST calls per on-demand qualification; optional server-side caching later).
- **Security & privacy implications:** Strict GitHub URL validation (T9), sanitized untrusted text, zero token exposure.
- **Dependencies & prerequisites:** Existing GitHub REST client (`services/api/app/github_client.py`).
- **Acceptance criteria:** `GET /api/v1/github/qualify` returns deterministic signals (`pass`/`warn`/`fail`), competing open PR count, license/archived/`CONTRIBUTING.md` status, and readiness tier; UI displays qualification breakdown inline on Opportunity cards (**implementing in this milestone**).

#### `P1-2`: Zero-Execution Dependency Vulnerability Intelligence via OSV.dev (`Stage 3`)
- **User problem:** Contributors fixing bugs or security issues lack visibility into known CVEs in the repository's dependencies without running local scanners.
- **Competitor / market evidence:** Snyk, Dependabot, Renovate, and Google's OSV-Scanner provide dependency advisory intelligence; OSV.dev offers a free, open, unauthenticated batch REST API.
- **Expected user value:** Immediate CVE/GHSA advisory awareness extracted safely from pinned-commit manifests/lockfiles (`package.json`, `package-lock.json`, `requirements.txt`, `pyproject.toml`, `go.mod`, `Cargo.toml`).
- **Technical feasibility:** High — batch query to `https://api.osv.dev/v1/querybatch` from Stage 2 parsed dependencies.
- **Implementation complexity:** Medium (manifest dependency parser + OSV batch client + normalized findings with explicit scanner caveats + UI findings tab).
- **Infrastructure & operational cost:** Zero licensing cost (OSV.dev public API; graceful timeout/degradation if unreachable).
- **Security & privacy implications:** Zero untrusted code execution; fixed outbound target (`api.osv.dev`, no SSRF); strictly labels findings as unconfirmed advisory matches (*"A scanner alert is not proof of exploitability"*).
- **Dependencies & prerequisites:** `P0-3` (Stage 2 manifest extraction).
- **Acceptance criteria:** Given parsed dependencies from a pinned commit, surfaces normalized OSV findings (package, version, advisory ID, summary, fixed versions, severity/source URL) with explicit unverified-scanner caveats and clean error fallback if OSV API is unavailable (**implementing in this milestone**).

#### `P1-3`: Aider-Inspired Structural Repo Map & Manifest Command Extraction (`Stage 2`)
- **User problem:** Dumping raw file trees wastes context tokens and misses architecture entrypoints, package scripts, and CI test commands.
- **Competitor / market evidence:** Aider's Repo Map & Cursor's structural context improve patch accuracy substantially over naive text search.
- **Expected user value:** Clear architectural overview (directory breakdown, entrypoint files, CI test/lint commands, manifest dependencies) usable by both humans and future Stage 4 planning agents.
- **Technical feasibility:** High — deterministic parsing of `git/trees` + manifests + `.github/workflows/*.yml`.
- **Implementation complexity:** Low-Medium (integrated directly into `P0-3`).
- **Infrastructure & operational cost:** Zero (pure in-memory parsing of bounded API responses).
- **Security & privacy implications:** Strictly treats workflow/script strings as untrusted hints; never executes extracted commands on API host.
- **Dependencies & prerequisites:** `P0-3`.
- **Acceptance criteria:** Inspection bundle displays directory summary, detected languages/frameworks, package managers, and candidate test/lint commands parsed from manifests and CI workflows (**implementing in this milestone**).

#### `P1-4`: Provider-Neutral AI Change Plan & Cost-Bounded Task Orchestration (`Stage 4`)
- **User problem:** Jumping straight from an issue to code edits causes unfocused diffs and unpredictable LLM bills.
- **Competitor / market evidence:** Devin and Copilot Workspace use explicit planning steps before editing; OpenHands supports provider-neutral LLMs (Ollama + hosted).
- **Expected user value:** Reviewable, structured implementation plan (problem, evidence, target files, risks, validation plan) before running an agent.
- **Technical feasibility:** High (depends on provider keys / Ollama config + `C-CTX-1` context bundles).
- **Implementation complexity:** High (Postgres job queue per ADR-0005, provider-neutral adapter, token/cost budget enforcement).
- **Infrastructure & operational cost:** Variable LLM token cost; mitigated via strict per-task token caps and local Ollama support.
- **Security & privacy implications:** Untrusted repo text isolated as data; zero platform secrets in prompts (T13, T19).
- **Dependencies & prerequisites:** `P0-3` (`C-CTX-1`), `P0-1` (auth/quotas), LLM provider key or Ollama runtime.
- **Acceptance criteria:** Generates bounded change plan referencing inspected files/commit SHA; enforces token budget and cancellation.

---

### P2: Advanced Capabilities & Lifecycle Completion

#### `P2-1`: Isolated Sandboxed Execution & Auditable Validation (`Stage 5`)
- **User problem:** Running untrusted repository tests/linters or Semgrep on the host is unsafe (T10/T11).
- **Competitor / market evidence:** OpenHands (Docker/microVM), GitHub Copilot (cloud sandboxes), SWE-agent (containers).
- **Expected user value:** Safe automated execution of tests, linters, type checks, and Semgrep rules with captured logs and exit codes.
- **Technical feasibility:** Medium — requires container/microVM runtime outside Render web dynos (`ADR-0006` decision `D-2`).
- **Implementation complexity:** High.
- **Infrastructure & operational cost:** Medium (dedicated worker host with gVisor/Firecracker or isolated Docker runner).
- **Security & privacy implications:** Enforces T11/T12 (no Docker socket, default-deny egress + registry allowlist, resource/wall-clock caps).
- **Dependencies & prerequisites:** Supervisor decision `D-2` (sandbox host platform) + `P1-4`.
- **Acceptance criteria:** Untrusted test/Semgrep runs execute in disposable isolated containers and produce auditable validation reports.

#### `P2-2`: Patch-Hash-Bound Diff Review & Explicit Human Approval Gate (`Stage 6`)
- **User problem:** Developers need complete visibility into AI-generated diffs, validation logs, and risks before any GitHub write occurs.
- **Competitor / market evidence:** CodeRabbit & GitHub PR reviews highlight line-level risk; our charter requires explicit server-enforced human approval before writes.
- **Expected user value:** Side-by-side/unified diff viewer, test/security pass summary, and explicit Approve / Reject / Request Revision actions.
- **Technical feasibility:** High once Stage 4/5 outputs exist.
- **Implementation complexity:** Medium.
- **Infrastructure & operational cost:** Low.
- **Security & privacy implications:** Approval record bound to exact SHA-256 patch digest (T14, T15); append-only audit log.
- **Dependencies & prerequisites:** `P0-1`, `P2-1`.
- **Acceptance criteria:** No branch push or PR creation can execute without an exact matching approval record.

#### `P2-3`: Authorized Draft PR Creation & CI/Maintainer Outcome Tracking (`Stage 7`)
- **User problem:** Tracking whether submitted PRs pass CI, get maintainer feedback, or merge is fragmented.
- **Competitor / market evidence:** Copilot coding agent & Devin create PRs; none track maintainer acceptance rates as a quality feedback loop for contributor discovery.
- **Expected user value:** Creates one clean draft PR with issue reference, summary, test results, and limitations; tracks CI/merge/rejection outcomes.
- **Technical feasibility:** High via GitHub REST API (requires Stage 7 fork/PR permission spike from `AUTH_ASSESSMENT.md`).
- **Implementation complexity:** Medium-High.
- **Infrastructure & operational cost:** Low.
- **Security & privacy implications:** Server-enforced approval check immediately before write; duplicate PR prevention.
- **Dependencies & prerequisites:** `P0-1`, `P2-2`, Stage 7 GitHub permission spike.
- **Acceptance criteria:** Creates draft PR only after approval; syncs PR state and CI checks.

#### `P2-4`: Task-Specific Model Routing & Cost Telemetry (`Stage 4/8`)
- **User problem:** Using frontier models for every summarization/triage step inflates operating costs.
- **Competitor / market evidence:** Cursor and Aider use fast/cheap models for indexing/edits and stronger models for planning/review.
- **Expected user value:** Predictable, transparent per-task cost and latency reporting.
- **Technical feasibility:** High via provider-neutral adapter.
- **Implementation complexity:** Medium.
- **Infrastructure & operational cost:** Reduces LLM spend significantly.
- **Security & privacy implications:** Redacts secrets before telemetry/tracing (T5).
- **Dependencies & prerequisites:** `P1-4`.
- **Acceptance criteria:** Users choose model tier/local Ollama and view per-run token/cost breakdown.

---

### P3: Experimental & Future Opportunities

- **`P3-1`: Scheduled Discovery & Daily Quotas (`Stage 8`)** — Postgres job queue (`ADR-0005`) running bounded daily discovery digests with per-repo/per-user limits.
- **`P3-2`: SCIP / AST Symbol Graph & Semantic Embeddings (`Stage 2/3+`)** — Optional Sourcegraph SCIP or tree-sitter symbol indexing for massive multi-module repositories.
- **`P3-3`: Multi-Agent Independent Review Loop (`Stage 4/6+`)** — Separate planner, coder, and adversarial reviewer roles (inspired by Qodo 2.0) gated behind reliable single-agent completion.
- **`P3-4`: Skill-Profile Matching & Maintainer Acceptance Analytics (`Stage 8/9`)** — Ranks opportunities using historical merge rates and developer language/framework preferences.

---

## 3. Selected Immediate Implementation Scope (This Milestone)

To move OSS Contributor AI decisively beyond basic GitHub search without blocking on owner secrets (`B-2`) or sandbox hosting (`D-2`), this milestone implements **four high-impact P0/P1 capabilities end-to-end** (Backend + DB Migration + Frontend + Tests + CI):

1. **`P1-1` Opportunity Qualification & Anti-Slop Readiness Engine** (`GET /api/v1/github/qualify` + inline Readiness Panel & signals on `OpportunityCard`).
2. **`P0-3` & `P1-3` Stage 2 Zero-Execution Repository Inspection, Structural Repo Map & Context Persistence** (`POST /api/v1/contexts`, `GET /api/v1/contexts`, `GET /api/v1/contexts/{id}`, Postgres migration `0002`, zero-subprocess verification test, and interactive Context Workspace UI).
3. **`P1-2` Stage 3 Zero-Execution Dependency Vulnerability Intelligence via OSV.dev** (manifest dependency extraction + `api.osv.dev/v1/querybatch` lookup + explicit scanner caveats + Security Findings UI tab).
4. **`P0-2` CI Web Test Gate** (add `npm test` to `.github/workflows/ci.yml` on Node 22 alongside lint and build).
