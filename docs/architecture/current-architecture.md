# Current Architecture and Alignment Plan

**Last reviewed:** 17 December 2026
**Baseline:** `main` at `9a482a4c6f63e5031fef2c8252fec905f0873a82`, including PR #127's incremental `app.core` foundation and compatibility imports plus non-root API container startup. This is an evidence-based architecture snapshot, not a CI or production-readiness certification.

## Implementation audit

For a source-backed stage-by-stage map of implemented capabilities, gaps, and verification status, see [Implementation Audit](./implementation-audit.md). The audit is not a production-readiness certification.

## 1. Verified implementation baseline

| Area | Current evidence | Alignment |
|---|---|---|
| Frontend | `apps/web/package.json` uses Next.js 15 and React 19 | Keep |
| Backend | `services/api/pyproject.toml` uses FastAPI, SQLAlchemy 2, Alembic, PostgreSQL driver, HTTPX | Keep |
| Authentication | `services/api/app/auth.py` implements opaque hashed sessions, cookie controls, CSRF/origin protections; `main.py` registers auth routes and access middleware | Keep; verify full GitHub App/OAuth configuration and scopes |
| API domains | `services/api/app/main.py` registers auth, AI provider/agent, GitHub, connected GitHub, opportunities, contexts, tasks, reviews, contributions, preferences, jobs, insights, metrics, readiness, and sandbox routes | Preserve domain boundaries; keep dashboard insights read-only and owner-scoped |
| Persistence | SQLAlchemy/Alembic/PostgreSQL; current migration history reaches `0021` for content-free model usage events; ADR-0002 | Keep PostgreSQL as durable source of truth; verify PostgreSQL migration parity on the active PR |
| Background work | PostgreSQL-backed job queue and worker/interactive run path are documented in ADR-0005 and deployment architecture | Keep initially; no default Redis/Celery migration |
| Agent integration | Provider-neutral coding adapters, declarative agent registry, usage-ranked single-agent selection, and optional FreeLLMAPI gateway support are present on PR #94 for Plan/Develop | Keep one compatible agent per integrated stage; custom profiles remain optional overrides; multi-agent delegation remains gated |
| Sandbox | `@vercel/sandbox` dependency in frontend; ADR-0008 describes Vercel Sandbox control-plane routes, authenticated API-to-control-plane calls, detached commands and provider abstraction | Preserve and harden; verify live configuration and limits |
| Deployment | Free-tier topology documented in `docs/deployment/free-tier-architecture.md` | Respect non-commercial and quota constraints; no paid resources assumed |
| Observability/operations | readiness, rate limits, sandbox quotas, model-usage ledger, GitHub Actions Build Monitor, authored-PR activity, quality/security findings, tests and runbooks are documented | Verify deployed worker, live sandbox, egress, backup/restore, and release evidence before production-ready claims |

## 2. Target architecture

The target architecture is the one in `docs/product-spec.md`: Next.js UI → FastAPI API → durable PostgreSQL workflow state/job queue → lifecycle orchestrator → provider-neutral model/agent adapters → isolated sandbox → independent validation → policy-controlled GitHub contribution → PR/CI/review tracking.

The orchestrator is the critical architectural center of gravity. PR #34 adds the first durable implementation with workflow/stage records, PostgreSQL job dispatch, checkpoints, retries, pause/resume/cancel controls, and worker-lease recovery. Full stage-by-stage integration, crash recovery, and production-like E2E still require verification.

## 3. Gaps and misalignment to resolve

1. **Product lifecycle naming:** existing roadmap has a 12-step user journey and 10 numbered implementation stages. Preserve implementation stages as delivery milestones, but standardize the product lifecycle everywhere on the eight names in the product spec.
2. **Human setup model:** GitHub authentication is the only required setup activity for the core workspace. Provider/model and agent-profile configuration is optional. In AI_MODE, built-in Plan/Develop agents can use a validated per-user FreeLLMAPI gateway without requiring per-agent profiles; review-before-submit remains the default when no ready custom Coding profile opts into the existing submission policy. Preferences/autonomy limits remain optional controls.
3. **Agent strategy:** current ADR-0007 is single-agent oriented. Keep single-agent as the first reliable execution mode; define multi-agent as specialized role delegation behind the same orchestration contracts.
4. **Submission autonomy:** ADR-0009 is accepted. The Coding profile stores either autonomous validated PR submission or review-before-submit. The workflow applies this policy server-side and records policy-attributed approvals. Patch integrity, validation, permissions, and audit checks remain mandatory. Automatic PR merging is permanently prohibited.
5. **Queue strategy:** avoid introducing Redis/Celery from older generic diagrams. Current project decision is PostgreSQL-backed queue; revisit only with measured workload evidence and an ADR.
6. **Sandbox strategy:** generic Docker-on-host diagrams are stale for current deployment. Preserve the provider abstraction and Vercel Sandbox control-plane integration; never execute untrusted code in Render API or host process.
7. **Model framework:** do not add LangGraph solely because it was listed as an option in early docs. First evaluate the current explicit workflow/queue design; add a graph framework only if it solves a demonstrated complexity.
8. **Status accuracy:** route registration, dependencies, and docs do not prove that a full workflow works. Audit each stage against implementation, tests, configuration, CI, and deployed behavior before marking it complete.

## 4. Alignment sequence

- [x] Adopt `docs/product-spec.md` and `AGENTS.md` as canonical shared instructions.
- [ ] Update Claude/Gemini charters to require the canonical documents before work.
- [x] Reconcile README and roadmap wording with the eight-stage lifecycle and GitHub-only required setup; AI/provider configuration is optional.
- [x] Map existing API endpoints, database entities, jobs, agent adapters, insights and sandbox operations to the eight stage contracts.
- [x] Add the durable workflow/state-transition contracts and worker dispatch; stage-by-stage replay, PostgreSQL concurrency, and deployed recovery verification remain open.
- [ ] Verify single-agent end-to-end execution before enabling multi-agent delegation.
- [ ] Add integration/e2e evidence for the full lifecycle and update status only after verification.

## 5. Explicit non-goals for this alignment

- No greenfield rewrite.
- No replacement of Next.js, FastAPI, PostgreSQL, or the current sandbox provider without evidence and an accepted ADR.
- No automatic PR merge.
- No unconditional addition of Redis, Celery, LangGraph, Kafka, Kubernetes, or extra microservices.
- No claim that production is ready based only on source-level inspection.
