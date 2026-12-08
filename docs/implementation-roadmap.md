# Historical OSS Contributor AI — M0–M1 Implementation Planning Snapshot

> **Archive notice (8 December 2026):** This checklist preserves the original M0–M5 implementation plan and its historical task status. Its unchecked boxes and older architecture descriptions are not the current project status. Use [`docs/roadmap.md`](roadmap.md) as the canonical delivery/verification tracker, [`docs/product-spec.md`](product-spec.md) for current requirements, and [`docs/production-readiness.md`](production-readiness.md) for owner/live operational gates. Do not restart work or add replacement features solely because a historical checkbox below is unchecked.

**Last reviewed:** 2026-12-08  
**Current implementation:** The free-first GitHub workspace, eight-stage workflow, Build Monitor/contribution tracking/quality evidence, per-user provider infrastructure, FreeLLMAPI adapter and usage ledger, and registry-driven Plan/Develop selection are implemented in source. The FreeLLMAPI work is on draft PR #94 and remains subject to the final CI/test/fix phase. 
**Production deployment:** Separate owner/live verification gate; source implementation does not imply deployment readiness.

## Status legend

- [ ] **Pending** — not started.
- [~] **In progress** — implementation started; acceptance criteria not all met.
- [x] **Implemented** — code and required tests are complete.
- [!] **Blocked** — external dependency or decision prevents progress.
- [>] **Deferred** — intentionally scheduled for a later milestone.

## Product goal

Build a safe, multi-user, free-first open-source contribution workspace. Users sign in with their own GitHub identity and can use deterministic repository/issue discovery, qualification, task management, build/PR tracking, and quality/security reporting without AI. Users may optionally connect their own AI providers and configure agents for assisted planning and implementation. The platform must preserve strict per-user data and credential isolation, bounded execution, auditability, and human approval before creating/publishing a draft PR.

## Delivery principles and non-goals

1. User-owned GitHub OAuth credentials and AI provider credentials must never be shared across users or placed in global environment variables.
2. Provider credentials must be encrypted at rest. API responses, logs, metrics, traces, and frontend state must never expose raw secrets.
3. Model provider, model router, and AI agent are separate abstractions:
   - **Provider**: inference service (OpenRouter, Ollama, or compatible endpoint).
   - **Model router**: selects a configured model, applies fallback and retry policy, and enforces budgets.
   - **Agent**: role/task behavior (research, qualification, planning, coding, testing, review, security).
4. A provider being listed in the UI does not mean it is connected or available. Availability must be verified.
5. Free model availability, model IDs, quotas, and rate limits change. Do not hardcode a claim that a model is permanently free.
6. Ollama is reachable only if the backend can securely reach the user's configured Ollama endpoint. A localhost URL in a cloud-hosted API points to the API container, not the user's laptop.
7. Generated changes run only in the isolated sandbox. Never execute untrusted repository code in the API process.
8. Agents may prepare and validate changes, but a user must explicitly approve the exact patch hash before a draft PR is created. No autonomous merge or direct push to protected branches.
9. Deployment is a separate release gate. Continue implementation on feature branches and use CI/local tests while deployment capacity is unavailable.

## Existing foundation (verified from the current main branch)

- [x] GitHub OAuth/session model, encrypted GitHub tokens, and user identity model exist in code.
- [x] Per-user GitHub credential record keyed by user ID exists.
- [x] Provider-neutral structured model interface exists in `services/api/app/task_planner.py`.
- [x] Environment-configured OpenRouter and Ollama adapters exist in `task_planner.py`.
- [x] Existing model configuration is environment-based (`OPENROUTER_API_KEY`, `OLLAMA_BASE_URL`, `LLM_MODEL`); it is **not yet per-user provider management**.
- [x] A provider-neutral coding-agent interface and sandbox-backed coding adapters exist.
- [x] Task planning, patch scope checks, validation, human approval, and draft-PR workflow components exist.
- [x] User preferences, background jobs, sandbox quotas/usage ledger, and operations dashboard exist.
- [x] Dashboard has authenticated workspace navigation and Operations & Settings section.
- [!] Production auth, OAuth secrets, encryption key, database and sandbox readiness still require deployment-environment verification. Do not infer readiness from source code.
- [!] End-to-end autonomous flow must be proven against real integrations; the existence of individual modules is not proof of full workflow completion.

## Milestone plan

### M0 — Baseline and project control

- [x] Confirm current branch baseline and existing architecture.
- [x] Create this living implementation roadmap.
- [ ] Reconcile every README/roadmap stage against actual route, test, and integration evidence.
- [ ] Add CI status and test evidence links for every milestone.
- [ ] Maintain a release checklist and known-blockers section.

### M1 — Per-user AI Provider Management & Model Router foundation

**Goal:** Each approved user can securely configure their own inference provider(s), choose a model, validate connectivity, and define primary/fallback routing without sharing credentials with other users.

#### M1.1 Provider configuration and secret storage

- [~] Add persistent provider-credential records owned by `user_id` (SQLAlchemy model and Alembic migration added; migration/test validation pending).
- [~] Support OpenRouter API key configuration (encrypted per-user API endpoint added; integration tests pending).
- [~] Support Ollama endpoint configuration (HTTPS and public-IP checks added; robust egress/DNS-rebinding controls still require security review).
- [ ] Support an OpenAI-compatible provider only after its endpoint validation and security policy are defined.
- [x] Encrypt provider API keys with the existing `TokenCipher` / `TOKEN_ENCRYPTION_KEY` key ring in the new save endpoint.
- [x] Never return stored ciphertext or plaintext secrets from provider status/list responses.
- [x] Return only safe metadata: provider, configured, enabled, selected model, last-four key hint, last validation status/time.
- [~] Add create/update, list, validate/test-connection, enable/disable, and delete operations (API endpoints and per-user secret-isolation integration test added; CI execution pending).
- [x] Require authenticated, approved user; enforce CSRF on writes; scope every provider DB query by current user.
- [~] Add migration and downgrade (migration added; execution test pending); add schema and encryption/decryption tests.
- [ ] Ensure provider secret values are excluded from repr, errors, logs, and telemetry.

#### M1.2 Model catalog and connection validation

- [~] Fetch provider model catalog (authenticated OpenRouter `/models` and Ollama `/api/tags` API added; catalog selector UI added; provider model validation added; automated catalog tests pending).
- [~] Return provider-supplied free/paid metadata only when OpenRouter supplies pricing, with retrieval timestamp; frontend selector added; automated UI tests pending.
- [~] Validate selected model against the connected provider catalog or provider-specific validation endpoint (API implementation added; automated tests pending).
- [ ] Add request timeouts, response-size limits, safe error normalization, and rate-limit handling.
- [~] Prevent arbitrary internal/private network endpoint access (public-IP checks repeat before provider calls and router target loading; production egress firewall/proxy remains a release blocker because application DNS checks cannot close TOCTOU alone).
- [ ] Add provider health status and last successful validation time.

#### M1.3 Model routing and fallback

- [x] Define typed provider/model targets and a bounded router interface in `app/model_router.py`.
- [x] Load enabled primary/fallback model targets from the authenticated user’s provider rows in user-configured priority order.
- [x] Retry only transient transport/429/5xx failures; do not fallback on auth/configuration or malformed-request errors.
- [~] Bound retry count, total inference latency and output tokens; account for provider-reported token/cost usage against task budgets (Ollama cost remains unreported by the provider).
- [x] Record provider/model, latency, token usage, retry/fallback and outcome metadata in task audit events without prompts or secrets.
- [ ] Preserve existing deterministic-evidence behavior when no external model is configured.
- [x] Integrate task planning and the Vercel Sandbox coding agent through the authenticated user's encrypted provider credentials; signed-in planning stays deterministic without a provider and coding is blocked until one is connected.
- [~] Add router unit tests for primary success, fallback success, exhausted retries, non-retryable errors and total timeout; add per-user CRUD/isolation and DNS-rebinding tests. CI execution and remaining catalog/API tests pending.

#### M1 acceptance criteria

- [ ] User A can save and use their provider key; User B cannot read, overwrite, delete, or invoke it.
- [ ] No secret appears in GET responses, logs, errors, traces, or test snapshots.
- [ ] Invalid provider credentials fail validation with a safe actionable message.
- [ ] A configured fallback is used only for retryable provider failures and stays within the user's budget.
- [ ] Existing deterministic mode and existing environment-configured deployments remain backward-compatible during migration.
- [ ] Alembic upgrade/downgrade and full API test suite pass.
- [ ] Security tests prove per-user provider isolation and SSRF protections.
- [ ] API contract is documented before frontend integration.

### M2 — AI Agents dashboard and agent profiles

**Goal:** Give each user a fixed registry of specialized roles and an independently configurable provider/model, instructions, tool allowlist, execution budgets, fallback policy, and test history.

- [x] Add a fixed role registry: Research, Issue Qualification, Repository Analysis/Security, Planning, Coding, Testing, and Code Review.
- [~] Add user-scoped profile CRUD for enable/disable, connected provider/model selection, role instructions and role-specific tool allowlists.
- [~] Configure context/output-token/time/cost limits and per-profile fallback policy. Test runs enforce output, prompt-context, wall-clock and provider-reported cost limits; a future orchestrator must enforce these on every real agent action.
- [~] Provide a model-only test-run action and metadata-only execution history. Test runs do not execute tools, repository code, or GitHub writes.
- [x] Keep profile and test-run records isolated by user ID; history stores metadata only, never prompts or model outputs.
- [~] Add API, UI, accessibility, and cross-user tests (API isolation/test-run tests and a static UI render test added; CI execution and accessibility review pending).
- [ ] Wire profiles into the multi-agent task orchestrator and enforce per-agent budgets/tool permissions at each execution boundary (M3 dependency).

### M3 — Multi-agent orchestration

- [ ] Define workflow graph, agent inputs/outputs, typed contracts, and shared task state.
- [ ] Support sequential and bounded parallel stages; define dependencies and cancellation behavior.
- [ ] Add retry policy, idempotency, timeout, concurrency and budget controls.
- [ ] Persist agent run records, events, statuses, outputs, model/provider usage, and failure reasons.
- [ ] Prevent agents from overriding policy, approval state, protected paths, or user settings.
- [ ] Add observability and replayable audit trail.

### M4 — Complete autonomous contribution workflow

- [ ] Discovery of public repositories/issues with each user's own GitHub access where needed.
- [ ] Qualification: maintainer activity, issue freshness, labels, competing PRs, complexity and eligibility.
- [ ] Repository inspection and pinned commit context.
- [ ] Analysis and structured implementation plan with allowed file paths and safe validation commands.
- [ ] Human confirmation of task scope/budget before execution.
- [ ] Isolated coding-agent execution and patch collection.
- [ ] Patch scope/protected-file validation and sandbox tests.
- [ ] Independent code review and security review.
- [ ] Explicit human approval bound to patch SHA-256.
- [ ] Create draft PR from user's own GitHub identity/token.
- [ ] Sync CI/maintainer outcomes and record feedback.
- [ ] E2E tests for success, failure, cancellation, retries, stale commit, policy violation and cross-user access.

### M5 — Production readiness and release

- [ ] Verify production OAuth callback and session-cookie configuration.
- [ ] Verify `AUTH_REQUIRED=true` only after all OAuth, DB and encryption settings are provisioned.
- [ ] Verify database migrations and backup/restore strategy.
- [ ] Verify sandbox runner secrets, isolation, quotas, cleanup, and concurrency.
- [ ] Verify per-user GitHub and AI credentials isolation in deployed environment.
- [ ] Verify CORS, CSRF, rate limits, request limits, security headers and secret redaction.
- [ ] Verify readiness endpoint and monitoring/alerts.
- [ ] Verify frontend routes, SEO, login, dashboard, AI Agents, provider test, task execution and draft PR.
- [ ] Run full production smoke test after deployment capacity is available.
- [ ] Record release commit, deployment IDs, test date, and rollback procedure.

## Current implementation tracker

| Work item | Status | Evidence / notes |
|---|---|---|
| OAuth and user identity foundation | Implemented in source | `auth.py`, `models.py`, OAuth routes |
| Encrypted GitHub credential storage | Implemented in source | `GitHubCredential`, `crypto.py` |
| OpenRouter adapter | Implemented, env-configured | `task_planner.py` |
| Ollama adapter | Implemented, env-configured | `task_planner.py` |
| Per-user AI provider storage/API | In progress | `ai_provider_store.py`, `routes/ai_providers.py`, migration `0009`; integration tests pending |
| Model catalog and provider validation | In progress | Authenticated model catalog, selected-model verification and priority selector added; automated catalog/API tests pending |
| Per-user model router/fallback | In progress | `model_router.py`; user-defined priority, bounded latency/output tokens, usage audit metadata and task planner/coding-agent integration added; tests/CI and production egress review pending |
| AI Agents dashboard tab | In progress | Per-user provider panel plus role-profile editor, provider/model assignment, bounded instructions/tool allowlists, profile test-run and metadata history; orchestration integration pending |
| Multi-agent orchestration | Pending | M3 |
| End-to-end autonomous workflow proof | Pending | M4 |
| Production deployment verification | Deferred | Deployment capacity unavailable |

## Decisions and constraints

- Default provider order is user-configurable; do not hardcode one provider as universally preferred.
- Initial supported providers: OpenRouter and Ollama. Add generic OpenAI-compatible endpoints only with strict SSRF protections.
- User-provided keys are the default for multi-user operation. Platform-wide shared provider keys are not used for user-specific inference.
- Store credentials encrypted using the existing application key ring. Key rotation must preserve decryptability.
- Do not store raw prompts/responses in observability by default; collect metadata and redact sensitive content.
- A model's "free" status is advisory and must be refreshed from the provider catalog; usage caps and fallbacks still apply.
- Keep human approval mandatory before PR creation and never auto-merge.

## Blockers / external dependencies

- [ ] Confirm deployment quota availability before production rollout.
- [ ] Confirm production `TOKEN_ENCRYPTION_KEY` is configured and backed up securely.
- [ ] Confirm production database supports Alembic migration execution.
- [ ] Confirm sandbox runner is provisioned and within free-tier limits.
- [ ] Decide whether generic custom OpenAI-compatible endpoints are included in initial M1 or deferred until SSRF controls are reviewed.

## Change log

| Date | Change |
|---|---|
| 2026-12-02 | Created living roadmap and acceptance checklist. Verified current source includes env-configured OpenRouter/Ollama adapters, GitHub OAuth/token encryption, sandbox coding-agent interface, task workflow components, preferences and operations UI. |\n| 2026-12-02 | Started M1 on `feat/per-user-ai-provider-management`: added per-user provider table, migration `0009`, authenticated provider CRUD/validation API, encrypted OpenRouter key storage, Ollama URL checks, and initial endpoint validation tests. Full test/CI verification and model-router implementation remain pending. |


| 2026-12-02 | Added bounded routing, per-user priority, output-token caps, task usage budgets/audit telemetry, user-specific coding-agent routing, model catalog/selected-model validation, DNS revalidation and per-user provider CRUD/isolation tests. CI execution, catalog integration coverage, and production egress firewall review remain pending. |
| 2026-12-02 | Started M2 on `feat/per-user-agent-profiles`: added seven-role registry, user-scoped agent profile/test-run tables (migration `0010`), profile CRUD, role-bounded tool allowlists, model-only test-run endpoint, metadata-only run history, and Agent Profiles UI. Orchestrator integration, CI execution, and accessibility review remain pending. |
| 2026-12-02 | Started M2 on `feat/per-user-agent-profiles`: added seven-role agent registry, user-scoped agent profile and test-run history tables (migration `0010`), profile CRUD, tool allowlist validation, model-only test-run endpoint, metadata-only run history, and Agent Profiles UI. Profile-to-orchestrator wiring, CI and accessibility validation remain pending. |
