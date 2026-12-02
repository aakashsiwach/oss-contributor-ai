# Changelog — OSS Contributor AI

## Unreleased (PR #21 — Vercel Sandbox Control Plane & Production Readiness)

### Architecture & Infrastructure
- **ADR-0008 (Vercel Sandbox Control Plane):** Added Option A authenticated TypeScript control-plane adapter under `apps/web/app/vercel-sandbox/` using `@vercel/sandbox@5.1.0` (`export const runtime = "nodejs"`), keeping all execution off the Render FastAPI dyno while preserving zero-paid-infrastructure limits and isolating `/vercel-sandbox/*` from Next.js `/api/*` rewrites.
- **Provider Abstraction:** Added `SandboxProvider` Protocol, `VercelSandboxProvider` (async detached `runCommand`, bounded polling, cancellation, `stop`/`delete`, telemetry capture), and `LegacySandboxProvider` in `services/api/app/sandbox_provider.py`.
- **`FREE_TIER_MODE` Centralized Policy & Quota Ledger (Migration `0007`):** Added `sandbox_usage_ledger` table, conservative Hobby circuit breakers (`4h` active CPU monthly cap, `150` runs/month, `30` runs/user/month, `2` concurrent sandboxes), stale workspace recovery (`reconcile_stale_workspaces`), and `GET /api/v1/sandbox/quota`.

### Security, Reliability & Compliance
- **Rate Limiting (Threat `T6`):** Added sliding-window `RateLimitMiddleware` (`429` + `Retry-After` + `X-RateLimit-*` headers) with `/health` and `/ready` exempt.
- **Readiness Endpoint:** Added `GET /ready` probing PostgreSQL/SQLite connectivity, sandbox provider state, auth readiness, and `free_tier_mode`.
- **Patch & Log Hardening:** Extended `parse_and_validate_patch` to reject symbolic links (`120000`), executable permissions (`100755`), >25 files, >256 KiB patches, and metadata-only corrupt patches; added `redact_secrets` masking credentials/Bearer tokens before persisting `logs_excerpt` or returning `output_excerpt`.
- **Audit-Safe Retention:** Updated `_run_retention_cleanup` to preserve tasks and contexts referenced by `TaskApproval` or `ContributionPullRequest` records.
- **Dependencies:** Upgraded `cryptography>=50.0.0,<52.0` (`51.0.0`) and `pytest>=9.0.3,<10.0` (`9.2.0`) so `pip-audit --skip-editable` reports zero known vulnerabilities.

### Frontend, E2E & CI
- Added `OperationsPanel` isolated sandbox provider & Hobby quota monitor card (`getSandboxQuota`) and fixed mobile (`375px`) horizontal overflow CSS.
- Added full-stack headless Chromium Playwright E2E harness (`apps/web/e2e/run-e2e.mjs`) and expanded `.github/workflows/ci.yml` (`api`, `web`, `e2e`).
- Added operational documentation under `docs/production-readiness.md`, `docs/deployment/`, and `docs/runbooks/`.
