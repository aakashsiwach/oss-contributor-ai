# FreeLLMAPI Integration Plan

**Decision:** ADR-0010 (Accepted for staged implementation)  
**Selected configuration:** provider strategy `all`; adapter integration; usage tracking enabled  
**Current branch:** `feat/freellmapi-provider-adapter`  
**Current implementation status (8 December 2026):** Phases 1–4 are implemented in source on `feat/freellmapi-provider-adapter`: per-user gateway adapter and settings, content-free usage ledger/API/dashboard, registry-driven Plan/Develop agent selection and usage-ranked free fallback, and integrated provider/usage UI. The implementation also has a supporting dashboard slice for Build Monitor, authored-PR feedback, and detailed quality evidence. Phase 5 verification remains open; PR #94 is draft and must not be merged until the final test/fix pass closes CI failures.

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
| Persistence | PostgreSQL, SQLAlchemy, Alembic | Phase 1 has no schema change; Phase 2 adds `model_usage_events` in revision `0021` |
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

**Phase 1 verification status:** Implementation and regression coverage are present. The latest observed PR #94 CI run (`47987794806`) had a passing web job and passing API lint, format, dependency audit, and SQLite suite, but the API PostgreSQL test job failed and the dependent E2E job was skipped. This is not a green CI result. Keep the failure in the final verification/fix phase; do not mark the integration verified until the full current head passes.

## Phase 2 — durable usage tracking

**Implementation status:** Implemented on the feature branch.
- Alembic revision `0021` creates `model_usage_events`, with user cascade and optional task/workflow/profile references.
- Authenticated `GET /api/v1/ai/agents/usage` returns only the current user's events and summary.
- The Agent Usage panel displays request totals, known token totals, provider-reported costs, status, latency, fallback count, served model, and optional `X-Routed-Via` provider.
- Events are recorded for agent profile test runs, task planning, and completed coding-agent invocations. Failed agent test and task-planning calls are recorded with unknown usage when provider usage is unavailable.
- One row represents a logical invocation. `attempt_count` and `fallback_used` summarize routing; individual internal retries are not stored as separate rows.
- Prompt/completion/total token fields are nullable when the upstream does not report them. Explicit zero-cost reports are retained as provider-reported; missing cost is stored as unknown. No catalog-based cost estimates are currently generated.
- No event is emitted for a request that fails before model invocation or for coding-agent failures before a result is collected.
- The ledger never stores prompts, completions, source code, API keys, request headers, or raw provider payloads. A retention/cleanup policy remains an operational follow-up.

Schema fields include UUID, user/workflow/task/profile identifiers, agent role, configured provider, optional routed provider, requested and served model, nullable token counts, nullable cost and source, latency, status, fallback flag, attempt count, normalized error code, and timestamp.

**Verification:** SQLite migration and route tests are included in CI. PostgreSQL migration parity must also pass before the PR is marked ready.

## Phase 3 — agent routing and budgets

**Autonomous selection slice (implemented on this branch):**
- Agent definitions are centralized in `app/agent_registry.py` and declare lifecycle stage, existing executor contract, supported tools, and bounded default specialist instructions. Stage selection considers all compatible registry definitions for integrated Plan/Develop executors, including built-in agents without profiles. Untried agents receive a cold-start exploration turn; subsequent choices use recent role-specific usage outcomes and latency.
- Adding another agent for an already-integrated executor is a registry entry; it becomes eligible for automatic selection without a per-agent profile or task-route change. A custom profile is optional.
- Model routing uses the configured profile target first, then discovers FreeLLMAPI catalog models explicitly marked free. Free candidates are ranked by user- and role-scoped usage success/latency and capped by the existing three-target routing limit.
- A missing primary provider can fall back to a ready free FreeLLMAPI candidate. Unknown-price and paid catalog entries are never auto-selected as free fallbacks.
- Users connect FreeLLMAPI once in Provider Settings. After that, the built-in Plan and Develop agents run without custom profile setup; a ready custom profile is optional and overrides the defaults. Coding workflows default to review-before-submit when no ready custom Coding profile exists. No platform-wide key is shared.
- This does not activate other registered logical roles as executors, add parallel multi-agent delegation, or bypass the task scope, sandbox isolation, budgets, GitHub authorization, or human approval policy. Testing and code review still use their existing deterministic/validation paths until dedicated LLM executors are implemented.


Existing bounded fallback and task/profile token, wall-time and cost checks are retained. This integration does not expand autonomy or alter human approval gates.

- Confirm all agent roles use the existing provider/model target resolver and profile fallback policy.
- Preserve max attempts and total wall-clock bounds; do not retry auth/permission/bad-request errors.
- Enforce max-cost budgets only from provider-reported or explicitly estimated costs, with source recorded.
- Ensure cancellation interrupts model calls and does not emit success events.
- Keep multi-agent mode disabled until benchmark gates pass.

## Phase 4 — frontend and operations

**Implementation status:** Implemented.
- The existing provider settings UI exposes the FreeLLMAPI endpoint and unified key.
- A pre-save model preview lets the user load and select an exact model ID before saving.
- Provider status shows endpoint, key hint, selected model, and validation state.
- Agent Usage shows request/token totals and distinguishes provider-reported cost from unknown cost.
- Empty-state behavior remains available when no provider is configured or AI_MODE is disabled.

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


## Test the integration

1. Check out `feat/freellmapi-provider-adapter` in a local or staging environment.
2. Apply database migrations from `services/api` using the repository's normal Alembic workflow (`alembic upgrade head`).
3. Enable AI mode using the existing deployment configuration.
4. Ensure the FreeLLMAPI gateway is reachable from the API service over public HTTPS. The URL must end in `/v1`; do not enter a browser-local `localhost` URL or private-network address.
5. Open the dashboard's AI Agents / Models provider settings, choose **FreeLLMAPI**, enter the gateway URL and that user's gateway API key, click **Load available models**, choose a model, then **Save & test**.
6. With a validated per-user FreeLLMAPI gateway and AI_MODE enabled, the built-in Plan/Develop agents can be selected without creating a profile. A ready custom profile is optional and overrides the built-in selection; it must satisfy the existing provider, tool, budget, and test-readiness requirements.
7. Run an AI-assisted task planning/coding workflow and inspect Agent Usage for provider, served model, routed provider (when returned), tokens, latency, fallback status, and reported cost.

Use a test gateway and a low-cost model first. The PR does not provision a gateway, create provider credentials, deploy to production, or migrate production data.
