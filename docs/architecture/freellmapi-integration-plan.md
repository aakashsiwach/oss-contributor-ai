# FreeLLMAPI Integration Plan

**Decision:** ADR-0010 (Accepted for staged implementation)  
**Selected configuration:** provider strategy `all`; adapter integration; usage tracking enabled  
**Current branch:** `feat/freellmapi-provider-adapter`  
**Current implementation status:** Phase 1 adapter work is implemented and under CI verification; Phase 2 usage ledger and initial UI/API integration are implemented and under CI verification.

## Goals

- Offer FreeLLMAPI as an optional provider alongside all currently registered direct providers and Ollama.
- Reuse the existing OpenAI-compatible adapter, encrypted per-user credentials, model catalog endpoints, and bounded model router.
- Add endpoint validation without weakening the fixed-host security rule for existing hosted providers.
- Prepare a durable usage-accounting design without adding a database migration in Phase 1.
- Preserve FREE_MODE and all deterministic core workflows.

## Existing architecture to preserve

| Concern | Existing implementation | Integration |
|---|---|---|
| Provider registry | `app/provider_adapters.py` | Add `freellmapi` with OpenAI-compatible kind |
| Credentials | `UserAIProvider`, `TokenCipher` | Store each user's gateway key encrypted |
| Provider API | `routes/ai_providers.py` | Reuse upsert, preview, validate, catalog routes |
| Model calls | `OpenAICompatibleModelProvider` | Inject only the validated FreeLLMAPI base URL |
| Routing | `model_router.py` | Load FreeLLMAPI from the current user's enabled, validated row |
| Endpoint security | `provider_security.py` | Reuse public HTTPS/DNS/IP checks; require `/v1` |
| Persistence | PostgreSQL, SQLAlchemy, Alembic | No new table in Phase 1; Phase 2 adds usage events |
| Product mode | `FREE_MODE` / `AI_MODE` | No changes; provider remains optional |

## Provider behavior

- Base URL: user-owned HTTPS endpoint ending in `/v1`, e.g. `https://gateway.example.com/v1`.
- Model catalog: `GET /v1/models`.
- Completion: `POST /v1/chat/completions`.
- Authentication: per-user unified bearer key.
- Redirects: disabled.
- Model selection: exact model ID returned by the configured gateway catalog.
- Gateway URL: must resolve only to globally routable addresses. Localhost, RFC1918/private, loopback, link-local, reserved, userinfo, query and fragment are rejected.
- Cloud-hosted deployment cannot reach a developer's laptop `localhost`; use a public HTTPS deployment or an approved network path.

## Phase 1 tasks and exit criteria

1. Registry entry and typed provider identifier.
2. Reusable public HTTPS endpoint validator with DNS/IP checks and a required `/v1` suffix.
3. Save, preview, catalog and validate endpoints all validate the gateway URL.
4. Completion adapter reuses existing OpenAI-compatible JSON response parsing, usage extraction, timeouts, normalized errors and redirect policy.
5. Model router loads only the signed-in user's encrypted credential and revalidates URL immediately before use.
6. Tests cover registry, configuration, endpoint validation, model catalog, completion request, response parsing, token usage extraction, redirect handling and user isolation.
7. No new runtime dependency, service, migration, global credential or change to deterministic workflows.

**Phase 1 is complete only when the relevant API tests, Ruff lint/format, and existing provider/router regression tests pass.** The initial CI run found formatting issues; subsequent fixes are pushed and the latest branch checks must be green before testing. CI must be checked on the branch; a GitHub write operation is not evidence that tests passed.

## Phase 2 — durable usage tracking

**Implementation status:** Initial ledger, migration, owner-scoped API, and usage-panel display are implemented on the feature branch. The ledger currently records successful/failed logical model invocations from agent profile test runs and task planning, plus completed coding runs. It stores an aggregate route record with attempt count/fallback flag; it does not yet store a separate row for every internal provider retry. The coding adapter reports total tokens and cost but not a reliable prompt/completion split, so those fields remain NULL. Failed sandbox starts before a model request are not counted as inference events.

Add a PostgreSQL table (proposed name `model_usage_events`) via the next available Alembic revision after inspecting the current migration head. Suggested fields:

- UUID primary key; user foreign key with cascade.
- Optional workflow/run/task/profile identifiers, with only valid foreign keys after inspecting their model lifecycles.
- Agent role, provider, requested model, served model.
- Prompt, completion and total token counts (nullable when provider omits them).
- Reported cost, estimated cost, cost source (`provider_reported`, `catalog_estimate`, `unknown`).
- Latency milliseconds, attempt number, fallback flag, status, normalized error code.
- Created timestamp and correlation/idempotency key.

Never store prompts, completions, code, API keys, raw provider payloads, or headers. Persist one event per actual inference attempt so failed attempts and fallbacks are visible. Enforce user scoping on reads and retention policy. Avoid inventing cost when a gateway does not report it.

## Phase 3 — agent routing and budgets

Existing bounded fallback and task/profile token, wall-time and cost checks are retained. This integration does not expand autonomy or alter human approval gates.

- Confirm all agent roles use the existing provider/model target resolver and profile fallback policy.
- Preserve max attempts and total wall-clock bounds; do not retry auth/permission/bad-request errors.
- Enforce max-cost budgets only from provider-reported or explicitly estimated costs, with source recorded.
- Ensure cancellation interrupts model calls and does not emit success events.
- Keep multi-agent mode disabled until benchmark gates pass.

## Phase 4 — frontend and operations

- Add FreeLLMAPI to the existing provider settings registry-driven UI; no provider-specific duplicated setup flow.
- Show endpoint, key hint, selected model, validation state and usage totals.
- Show reported vs estimated vs unknown cost distinctly.
- Keep the UI functional when no provider is configured or AI_MODE is disabled.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| SSRF / DNS rebinding | Validate scheme, host, IP/DNS answers and path at save and use; no redirects; production egress control |
| Single-user gateway assumptions | Require per-user gateway URL/key; never silently share one instance/key |
| Dynamic model list / virtual IDs | Validate selection against live catalog; add virtual IDs only after compatibility tests |
| Gateway quotas or outages | Existing bounded retry/fallback; surface normalized quota and availability errors |
| Missing/inaccurate usage | Store nullable usage and explicit source; do not fabricate |
| Privacy | Usage metadata only; no prompts, completions, code or credentials |
| Deterministic core regression | No change to FREE_MODE, GitHub discovery, qualification or task persistence |

## Out of scope

- Forking or embedding FreeLLMAPI.
- Hosting a shared platform gateway.
- Automatically provisioning provider keys or accounts.
- Treating FreeLLMAPI free-tier quotas as guaranteed.
- Enabling experimental fusion, tool calling, or multi-agent orchestration without compatibility and safety tests.
- Production deployment or changes to secrets.
