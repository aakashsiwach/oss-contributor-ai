# ADR-0011: Registry-driven agent selection and usage-ranked FreeLLMAPI fallback

- **Status:** Accepted for staged implementation
- **Date:** 8 December 2026
- **Decision owners:** OSS Contributor AI repository owner
- **Related:** ADR-0007 (provider/agent adapters), ADR-0010 (FreeLLMAPI gateway and usage accounting), product spec Sections 4–6

## Context

The product already has fixed per-user agent profiles and a bounded provider router. Task routes still name the Planning and Coding roles directly, and a selected provider/model can become unavailable after its profile was tested. FreeLLMAPI can expose a changing model catalog, while the usage ledger now records per-user, per-agent model outcomes.

The product specification requires provider-neutral agents, stable stage contracts, and single-agent execution before multi-agent delegation. Agent/model selection must not grant tools, bypass readiness checks, use another user's credentials, or treat unknown-price models as free.

## Decision

1. Centralize agent definitions in a declarative registry. Each definition includes a stable role, lifecycle stage, existing executor contract, description, and supported tools. Adding an agent for an already-integrated executor requires a registry entry and a configured/tested user profile; task routes select by stage/executor rather than hard-coded role names.
2. Select one compatible, enabled, tested profile per integrated stage. Use recent per-role model-usage success as the dominant signal, blend in agent-profile test-run success, and use latency as a tie-breaker. Preserve tool allowlists and existing GitHub scope/readiness gates.
3. Keep the configured profile provider/model as primary when available. Resolve credentials only from the authenticated user's provider rows.
4. When FreeLLMAPI is configured, discover its current model catalog during routing. Only catalog items with an explicit `free: true` value may be added as automatic free fallbacks. Missing pricing metadata is not evidence of zero cost.
5. Rank free candidates using recent `ModelUsageEvent` outcomes for the same user and agent role: smoothed success rate first, then lower latency, then stable catalog order. Keep one primary and at most two fallbacks under the existing time/token/cost budgets.
6. A model-not-found (404) response may advance to the next candidate. Authentication, permission, refusal, and malformed-request failures remain non-retryable.
7. This is single-agent selection, not multi-agent delegation. No new executor, tool permission, parallel execution, framework, service, or workflow stage is introduced. Other logical agent definitions remain non-executable until a compatible executor is implemented and benchmarked.

## Consequences

- New specialists can reuse an existing executor without adding another hard-coded role branch in task routes.
- Model selection improves from observed per-role outcomes while retaining a deterministic bounded fallback order.
- Runtime catalog discovery adds one FreeLLMAPI catalog request when a validated user gateway is configured.
- FreeLLMAPI model catalogs that omit pricing metadata do not contribute automatic fallback candidates. Users can still explicitly configure a paid/unknown-price model as their primary target.
- The router does not mutate saved profiles when it changes models for one invocation. Usage events preserve the selected/served model metadata for future ranking.
- Existing profile readiness, provider validation, user isolation, sandbox controls, task budgets, and submission policy remain authoritative.

## Acceptance criteria

- Agent definitions and stage/executor mappings live in one registry.
- Adding a compatible profile role to the registry makes it eligible for stage selection without editing task-route role branches.
- Stage selection considers only enabled, tested profiles whose configured tool allowlist satisfies executor requirements.
- FreeLLMAPI fallback candidates come only from the current authenticated user's validated gateway and catalog entries explicitly marked free.
- Agent and model ranking are scoped to user and role and use persisted success/latency data.
- Routing is capped at three targets; auth/permission/refusal failures do not fall through.
- Existing deterministic mode, FREE_MODE, single-agent execution, approval gates, and no-auto-merge policy remain unchanged.
- API tests, SQLite/PostgreSQL migrations, web checks, lint, format, and relevant regression suites pass before PR review.
