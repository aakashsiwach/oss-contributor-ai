# ADR-0011: Registry-driven agent selection and usage-ranked FreeLLMAPI fallback

- **Status:** Accepted for staged implementation
- **Date:** 8 December 2026
- **Decision owners:** OSS Contributor AI repository owner
- **Related:** ADR-0007 (provider/agent adapters), ADR-0010 (FreeLLMAPI gateway and usage accounting), product spec Sections 4–6

## Context

The product has per-user agent profiles and a bounded provider router. Requiring a separately configured profile for every lifecycle stage adds unnecessary setup, while a selected provider/model can become unavailable after testing. FreeLLMAPI exposes a changing model catalog, and the usage ledger records per-user, per-agent model outcomes.

The product specification requires provider-neutral agents, stable stage contracts, and single-agent execution before multi-agent delegation. Agent/model selection must not grant tools, bypass readiness checks, use another user's credentials, or treat unknown-price models as free.

## Decision

1. Centralize agent definitions in a declarative registry. Each definition includes a stable role, lifecycle stage, existing executor contract, description, bounded default instructions, and supported tools. A ready custom profile overrides the built-in default; for Plan and Develop, a connected FreeLLMAPI gateway is sufficient to run the built-in agent without configuring/testing a separate profile. New specialists for an existing executor can be added through the registry and optionally customized with a profile.
2. Select one compatible registry agent per integrated stage. Built-in definitions are eligible without a profile; if a custom profile row exists, it must be enabled, tested and tool-compatible. Give compatible agents with no prior run/usage history a bounded cold-start exploration turn; after that, rank agents using recent per-role model-usage success, blend in profile test-run success when available, and use latency as a tie-breaker. Preserve registry tool contracts and existing GitHub scope/readiness gates.
3. Connect FreeLLMAPI once per user in Provider Settings. Resolve credentials only from the authenticated user's provider rows. Use a ready custom profile's provider/model as primary when present; otherwise the built-in Plan/Develop agent uses the connected FreeLLMAPI catalog directly.
4. When FreeLLMAPI is configured, discover its current model catalog during routing. Only catalog items with an explicit `free: true` value may be added as automatic free fallbacks. Missing pricing metadata is not evidence of zero cost.
5. Rank free candidates using recent `ModelUsageEvent` outcomes for the same user and agent role: smoothed success rate first, then lower latency, then stable catalog order. Keep one primary and at most two fallbacks under the existing time/token/cost budgets.
6. A model-not-found (404) response may advance to the next candidate. Authentication, permission, refusal, and malformed-request failures remain non-retryable.
7. A Coding profile whose explicitly selected OpenRouter model ID ends in `:free` may use the same-account `openrouter/free` zero-price router as a resilience fallback even when general fallback is disabled. This exception must never include a paid model or a different provider; all broader fallback behavior remains explicitly opt-in.
8. Divide the coding model timeout across the number of candidates the active profile can actually use (one, two or three), rather than always reserving three shares. Keep the existing overall model-time cap and reserve validation time.
9. A profile-free built-in Coding agent may use the user's validated OpenRouter account only when its selected model ID explicitly ends in `:free` or equals `openrouter/free`. The primary must remain that free model, and any fallback is limited to the same-account `openrouter/free` zero-price router; a configured paid OpenRouter model does not qualify. FreeLLMAPI remains the preferred profile-free gateway when validated.
10. Missing account/server prerequisites for Develop (AI_MODE, a validated Coding/FreeLLMAPI provider or explicitly free OpenRouter model, or the user-scoped sandbox adapter) pause the workflow at Develop without consuming retries. After configuration is corrected, the existing resume operation creates a fresh idempotent stage attempt from that checkpoint; provider timeouts remain bounded retryable failures.
11. This is single-agent selection, not multi-agent delegation. The built-in profile-free path is enabled only for the existing Plan and Develop executors. Other logical agent definitions remain non-executable until a compatible executor is implemented and benchmarked. Starting a workflow without a ready custom Coding profile defaults to review-before-submit; gateway availability never grants PR submission autonomy.

## Consequences

- New specialists can reuse an existing executor without adding another hard-coded role branch in task routes.
- Users connect the FreeLLMAPI gateway once; they do not need to create and test separate Planning and Coding profiles to use the built-in agents.
- Model selection improves from observed per-role outcomes while retaining a deterministic bounded fallback order.
- Runtime catalog discovery adds one FreeLLMAPI catalog request when a validated user gateway is configured.
- FreeLLMAPI model catalogs that omit pricing metadata do not contribute automatic fallback candidates. Users can still explicitly configure a paid/unknown-price model as their primary target.
- The router does not mutate saved profiles when it changes models for one invocation. Usage events preserve the selected/served model metadata for future ranking.
- Existing custom-profile readiness, provider validation, user isolation, sandbox controls, task budgets, and submission policy remain authoritative. The default workflow policy is review-before-submit.

## Acceptance criteria

- Agent definitions and stage/executor mappings live in one registry.
- Adding a compatible registry definition for an existing executor makes it eligible for autonomous stage selection without creating a profile or editing task-route role branches.
- A validated user-owned FreeLLMAPI connection enables the built-in Plan and Develop agents without custom profile creation/testing.
- Stage selection considers only enabled, tested profiles whose configured tool allowlist satisfies executor requirements.
- FreeLLMAPI fallback candidates come only from the current authenticated user's validated gateway and catalog entries explicitly marked free.
- Agent and model ranking are scoped to user and role and use persisted success/latency data; untried registry agents receive a cold-start exploration turn.
- Routing is capped at three targets; auth/permission/refusal failures do not fall through.
- Existing deterministic mode, FREE_MODE, single-agent execution, approval gates, and no-auto-merge policy remain unchanged.
- API tests, SQLite/PostgreSQL migrations, web checks, lint, format, and relevant regression suites pass before PR review.


12. The built-in, profile-free coding path may use up to 180 seconds of the task's remaining wall-clock budget for model routing (with 10 seconds reserved for validation). The total is split across the actual route shape: one, two or three candidates. Standard and custom-profile routes retain the existing 90-second global model-routing cap and their configured per-profile wall-clock limit; all calls remain inside the task's token/cost/wall-clock budget.
