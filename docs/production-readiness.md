# Production Readiness Assessment & Evidence Ledger

**Assessment Date:** 2026-12-02  
**Target Architecture:** Zero-Paid Free Tier (Vercel Hobby + Vercel Sandbox Hobby + Render Free Docker + Neon Free PostgreSQL)

## 1. Local & CI Verification Evidence (Observed on `feat/vercel-sandbox-prod-readiness`)

| Area | Check Command | Observed Result | Scope & Conditions |
|---|---|---|---|
| Backend Formatting | `ruff format --check .` | Passed (`73 files already formatted`) | Local Python `3.12` venv |
| Backend Lint | `ruff check .` | Passed (`All checks passed!`) | Local Python `3.12` venv |
| Backend Security Audit | `pip-audit --skip-editable` | Passed (`No known vulnerabilities found`) | Upgraded `cryptography>=50.0.0` (`51.0.0`) & `pytest>=9.0.3` (`9.2.0`) |
| Backend Test Suite | `pytest -q` | Passed (`263 passed`, 0 failed, 1 warning) | SQLite temp DB + full Alembic `0001`–`0007` upgrade/downgrade + schema diff check; mocked external HTTP (`FakeGitHub`, `FakeOSV`, `MockTransport` runners) |
| Backend Postgres CI | `TEST_DATABASE_URL=postgresql://... pytest` | Verified in GitHub Actions `.github/workflows/ci.yml` `api` job | Runs full Alembic migrations & tests against `postgres:16` |
| Frontend Typecheck | `npx tsc --noEmit` | Passed (0 errors) | Strict TypeScript across dashboard, API client, and `/vercel-sandbox/*` adapter |
| Frontend Unit & Adapter Tests | `npm test` | Passed (`34 passed`, 0 failed) | Node test runner covering discovery, intelligence, API client, React SSR components, and `@vercel/sandbox` adapter contract/policy (`503`/`401`, detached commands, cancel, path/egress blocks, auto-cleanup) |
| Frontend Lint & Prod Build | `npm run lint && npm run build` | Passed (0 ESLint warnings/errors; compiled cleanly) | Includes `/vercel-sandbox/health`, `/sandboxes`, `/sandboxes/[name]{,/commands,/commands/[cmdId],/files,/stop}` |
| End-to-End Browser Test | `node e2e/run-e2e.mjs` (Playwright Chromium) | Passed (`1 passed`, 0 console/page errors) | Live Next.js + live FastAPI (`uvicorn`) + migrated SQLite (`0007`) + mock GitHub/OSV/Vercel Sandbox HTTP stub; verified full Stage 1–9 UI journey, XSS non-execution, keyboard navigation, and mobile (`375x812`) zero horizontal overflow |
| Frontend Supply Chain Audit | `npm audit --audit-level=moderate` | Reported 6 transitive advisories (1 moderate, 5 high) | `postcss <=8.5.22` (via `next@15.5.29`, requires major `next@16.4.6` upgrade) and `zod <4.6.6` (via `@vercel/cli-config` -> `@vercel/oidc` -> `@vercel/sandbox`, `--force` downgrades `@vercel/sandbox@3.6.1`). Tracked intentionally without breaking downgrade/major upgrade. |

## 2. Roadmap Stages (0–9) Implementation Status

- **Stage 0 (Foundation, Threat Model, ADRs, CI):** ADRs `0001`–`0008`, updated STRIDE threat model (`T1`–`T19`), `.env.example`, expanded CI (`api`, `web`, `e2e`), deployment guides, and operational runbooks.
- **Stage 1 (GitHub Auth & Discovery):** GitHub OAuth PKCE flow (`C-AUTH-1`), encrypted tokens (`MultiFernet`), server sessions, CSRF protection, repository/issue search, filters, pagination, saved opportunities, 429 handling.
- **Stage 2–3 (Inspection & Analysis):** Zero-execution repository inspection, untrusted docs boundary (XSS-safe), pinned SHA provenance, OSV advisories, static policy/quality leads.
- **Stage 4–5 (AI Planning, Agent & Vercel Sandbox):** Provider-neutral task planner, bounded scope controls, patch digest verification, `@vercel/sandbox@5.1.0` async detached control-plane adapter (`ADR-0008`), `VercelSandboxProvider` / `LegacySandboxProvider`, free-tier quota ledger (`sandbox_usage_ledger`, migration `0007`), fail-closed `503` when unconfigured, default `"deny-all"` network egress + private/metadata CIDR denies.
- **Stage 6–7 (Human Review & Draft PR Gateway):** Exact `patch_sha256`-bound `TaskApproval`, single GitHub PR creation gateway, `draft=True`, no auto-merge, PR & CI outcome sync.
- **Stage 8–9 (Operations, Queues, Hardening & Docs):** PostgreSQL job queue (`ADR-0005`), interactive degraded mode (`POST /api/v1/jobs/run-next`), preferences/quotas UI + Sandbox Hobby quota panel, metrics, `GET /ready` readiness endpoint, `RateLimitMiddleware` (`Threat T6`).

## 3. Known Limitations & Owner Actions Required Before Production GO

1. **Merge & Deploy Latest Code:** `https://oss-contributor-ai-api-docker.onrender.com` currently serves an older pre-auth baseline. Merge the integration PR and redeploy both Render (`services/api`) and Vercel (`apps/web`).
2. **Production Auth & Secrets (`OWNER ACTION REQUIRED`):** Provision `AUTH_REQUIRED=true`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_OAUTH_REDIRECT_URI`, `FRONTEND_URL`, and `TOKEN_ENCRYPTION_KEY` on Render so production saved opportunities and writes are authenticated per user.
3. **Vercel Sandbox Live Credentials & Smoke Test (`OWNER ACTION REQUIRED`):** Set identical random `SANDBOX_RUNNER_TOKEN` on Vercel + Render, set `SANDBOX_PROVIDER=vercel` and `SANDBOX_RUNNER_URL=https://oss-contributor-ai.vercel.app` on Render, ensure Vercel OIDC (or `VERCEL_TOKEN`, `VERCEL_PROJECT_ID`, `VERCEL_TEAM_ID`) is configured on Vercel, then run a live dry-run sandbox validation (`docs/deployment/vercel-sandbox.md`). Note: Live Vercel Sandbox microVM execution could not be verified without owner Vercel credentials.
4. **Vercel Hobby Commercial Restriction:** Vercel Hobby (including its 5 Active CPU hours/month Sandbox allowance) is restricted to **personal, non-commercial use**. Commercial deployment requires upgrading to a paid Vercel plan under explicit owner authorization.
5. **Render Free Worker Sleep Behavior:** Render Free does not provide free always-on background workers without inactivity spin-down limits. Scheduled background jobs work interactively via `POST /api/v1/jobs/run-next` or externally via `python -m app.worker` when a worker host is available.
6. **Neon Backup/Restore Verification (`OWNER ACTION REQUIRED`):** Execute a non-destructive Neon recovery branch drill per `docs/runbooks/database-recovery.md`.
