# ADR-0010: FreeLLMAPI gateway adapter and model usage accounting

- **Status:** Accepted for staged implementation
- **Date:** 7 December 2026
- **Decision owners:** OSS Contributor AI repository owner
- **Related:** ADR-0002 (PostgreSQL/SQLAlchemy/Alembic), ADR-0007 (provider/agent adapters), product spec Sections 2, 4, 5 and 6

## Context

OSS Contributor AI already has a provider registry, OpenAI-compatible completion adapter, per-user encrypted provider credentials, model catalog/validation endpoints, bounded primary/fallback routing, and token/cost usage fields on provider responses. Users want to connect FreeLLMAPI as an optional gateway while retaining direct hosted providers and Ollama.

FreeLLMAPI exposes OpenAI-compatible `/v1/chat/completions` and `/v1/models` endpoints. It is a gateway users may self-host. A local `localhost` URL from a user's browser is not reachable from the cloud API; the configured endpoint must be reachable by the API service.

The existing security model intentionally fixes hosted-provider endpoints to prevent SSRF. A gateway URL is user-controlled and must not weaken that boundary. FreeLLMAPI's documented local-first/single-user operating model also means OSS Contributor AI must not silently share one gateway credential or instance across unrelated users.

## Decision

1. Add FreeLLMAPI as a provider registry entry using the existing OpenAI-compatible adapter; do not embed or fork FreeLLMAPI's application, provider keys, database, or routing engine.
2. Keep provider selection per user. Each user supplies their own FreeLLMAPI gateway URL, unified API key, and selected model. Encrypt the key using the existing token cipher.
3. Accept only HTTPS URLs with a public DNS/IP destination, no userinfo, query or fragment, and a base path ending in `/v1`. Validate on save, catalog/validation requests, and again immediately before model execution. Do not follow redirects.
4. Keep existing direct providers and Ollama available. FreeLLMAPI is one optional provider target; existing bounded router and per-agent provider/model selection remain authoritative.
5. Preserve the product's FREE_MODE behavior. No provider or gateway configuration is required for deterministic discovery, qualification, task management, or tracking. No platform-wide gateway key may be used for a user's inference.
6. Enable durable per-inference usage accounting in a later implementation slice using the existing PostgreSQL/SQLAlchemy/Alembic stack. Record per-user and per-run metadata, provider/model, requested and served route, prompt/completion/total tokens, reported cost and source, latency, status, fallback use, and timestamp. Never store prompts, completions, source code, API keys, or raw provider response bodies in usage events.
7. Do not add a new service, queue, model framework, or FreeLLMAPI deployment dependency. Multi-agent execution remains gated by the existing quality, safety, cost and reliability criteria.

## Implementation sequence

- **Phase 1 — adapter and provider connection:** registry, HTTPS endpoint validation, model catalog, completion adapter, router target loading, and regression tests. No schema migration.
- **Phase 2 — usage ledger:** add a per-inference usage event table and migration; persist successful and failed attempts without content or secrets; preserve user isolation and idempotent correlation.
- **Phase 3 — agent policy and budgets:** ensure agent-specific provider/model choice, bounded fallback, cancellation and max-cost enforcement use actual usage evidence.
- **Phase 4 — UI and operations:** expose provider setup and per-user usage summaries, with unavailable/estimated costs clearly distinguished.
- **Phase 5 — verification:** provider contract tests, security tests, migration tests, end-to-end workflow, quota/failure/cancellation tests, and live gateway smoke test only with owner-supplied endpoint and credentials.

## Consequences

- FreeLLMAPI support is additive and does not alter direct provider behavior.
- User-hosted gateways require public HTTPS reachability from the API deployment. Localhost and private-network gateways are intentionally unsupported by the cloud API.
- DNS validation alone cannot eliminate DNS rebinding/time-of-check-to-time-of-use attacks. Production egress firewalling or a controlled outbound proxy remains required.
- FreeLLMAPI model IDs, virtual routing names, tool-call support, usage/cost fields, quotas and model availability may differ by gateway version/configuration. Start with standard chat completion and model catalog contracts; do not assume fusion or virtual models work until tested.
- Usage tracking will add database writes and retention considerations; the ledger must be content-free and per-user scoped.
- No production credential, deployment, or gateway hosting is authorized by this ADR.

## Acceptance criteria

- Existing provider registry and direct provider tests remain green.
- FreeLLMAPI can be configured with a user's own public HTTPS `/v1` endpoint and encrypted key.
- Model catalog and chat completion calls target only the validated gateway and do not follow redirects.
- Private, loopback, link-local, malformed, HTTP, and non-`/v1` URLs are rejected.
- Execution revalidates the saved URL and skips unsafe configuration.
- FREE_MODE and deterministic product paths are unaffected.
- Usage events are per-user, contain no prompt/completion/secret content, and accurately distinguish provider-reported from estimated costs.
