> **Evidence refresh — 4 December 2026:** The assessment below is retained as a 2 December historical ledger and contains stale deployment/baseline statements. Current repository CI evidence: PR #47 on main passed API, web, and full-stack E2E (run `47154922432`); open PR #48 passed web/API/E2E (run `47160988685`); open PR #49 passed web/API/E2E (run `47162435896`) and its main-only API container build reached READY. PRs #48 and #49 are not merged. Current live Render/Vercel inspection found the Render API service running but reporting `sandbox=unconfigured` and `sandbox_provider=legacy`; the separate Render PostgreSQL database is reported suspended by the Render control plane, despite the API's `/ready` response reporting database status `ok`. Treat this discrepancy as unresolved; do not resume the database without owner approval and a fresh check. The production Vercel Sandbox endpoint returned HTTP 503 during the last inspection. The main Next.js Vercel project has no observed `SANDBOX_RUNNER_TOKEN` environment-key metadata; no secret values were decrypted. A separate Vercel container/build helper project must not be confused with the main Next.js control-plane project. **Live microVM execution is not verified.** Required owner actions remain: authorize and configure the shared runner token/OIDC on the correct projects, configure Render's Vercel provider/runner URL/token, verify readiness, run a harmless create/execute/poll/cleanup smoke test, resolve database suspension safely, perform the database recovery drill, and verify the deployed worker. Do not upgrade plans or incur paid costs without explicit approval. See [the roadmap](roadmap.md) for current CI evidence.

# Production Readiness Assessment & Evidence Ledger

**Assessment Date:** 2026-12-02  
**Target Architecture:** Zero-Paid Free Tier (Vercel Hobby + Vercel Sandbox Hobby + Render Free Docker + Neon Free PostgreSQL)

## 1. Local & CI Verification Evidence (Observed on `feat/vercel-sandbox-prod-readiness`)

| Area | Check Command | Observed Result | Scope & Conditions |
|---|---|---|---|
| Backend Formatting | `ruff format --check .` | Passed (`73 files already formatted`) | Local Python `3.12` venv |
| Backend Lint | `ruff check .` | Passed (`All checks passed!`) | Local Python `3.12` venv |
| Backend Security Audit | `pip-audit --skip-editable` | Passed (`No known vulnerabilities found`) | Upgraded `cryptography>=50.0.0` (`51.0.0`) & `pytest>=9.0.3` (`9.2.0`) |
| Backend Test Suite | `pytest -q` | Passed (`267 passed`, 0 failed, 1 warning) | SQLite temp DB + full Alembic `0001`–`0007` upgrade/downgrade + schema diff check; mocked external HTTP (`FakeGitHub`, `FakeOSV`, `MockTransport` runners) |
| Backend Postgres CI | `TEST_DATABASE_URL=postgresql://... pytest` | Verified in GitHub Actions `.github/workflows/ci.yml` `api` job | Runs full Alembic migrations & tests against `postgres:16` |
| Frontend Typecheck | `npx tsc --noEmit` | Passed (0 errors) | Strict TypeScript across dashboard, API client, and `/vercel-sandbox/*` adapter |
| Frontend Unit & Adapter Tests | `npm test` | Passed (`34 passed`, 0 failed) | Node test runner covering discovery, intelligence, API client, React SSR components, and `@vercel/sandbox` adapter contract/policy (`503`/`401`, detached commands, cancel, path/egress blocks, auto-cleanup) |
| Frontend Lint & Prod Build | `npm run lint && npm run build` | Passed (0 ESLint warnings/errors; compiled cleanly) | Includes `/vercel-sandbox/health`, `/sandboxes`, `/sandboxes/[name]{,/commands,/commands/[cmdId],/files,/stop}` |
| End-to-End Browser Test | `node e2e/run-e2e.mjs` (Playwright Chromium) | Passed (`1 passed`, 0 console/page errors) | Live Next.js + live FastAPI (`uvicorn`) + migrated SQLite (`0007`) + mock GitHub/OSV/Vercel Sandbox HTTP stub; verified full Stage 1–9 UI journey, XSS non-execution, keyboard navigation, and mobile (`375x812`) zero horizontal overflow |
| Frontend Supply Chain Audit | `npm audit --audit-level=moderate` | Reported 6 transitive advisories (1 moderate, 5 high) | `postcss <=8.5.22` (via `next@15.5.29`, requires major `next@16.4.6` upgrade) and `zod <4.6.6` (via `@vercel/cli-config` -> `@vercel/oidc` -> `@vercel/sandbox`, `--force` downgrades `@vercel/sandbox@3.6.1`). Tracked intentionally without breaking downgrade/major upgrade. |

## 2. Section 18 Status Matrix & Roadmap Stages (0–9)

Status definitions follow Addendum Section 18 strictly (`IMPLEMENTED`, `UNIT TESTED`, `INTEGRATION TESTED`, `E2E TESTED`, `DEPLOYED`, `PRODUCTION VERIFIED`, `OWNER ACTION REQUIRED`, `BLOCKED`):

| Capability Area | Current Verified Status | Notes & Evidence |
|---|---|---|
| Discovery, Filters, Saved Opportunities, Qualification | `E2E TESTED` (mocked GitHub API); `DEPLOYED` (pre-PR baseline on Vercel/Render) | Live production backend runs pre-auth legacy version; redeploy needed for auth/full suite |
| GitHub OAuth PKCE Auth (`C-AUTH-1`), Sessions, CSRF | `INTEGRATION TESTED` (48 tests in `test_auth.py` on SQLite + Postgres CI); `OWNER ACTION REQUIRED` (`AUTH_REQUIRED=true` + GitHub App secrets in prod) | Production endpoints remain open until owner deploys secrets |
| Repo Inspection (`C-REPO-1`, `C-CTX-1`), OSV, Findings | `E2E TESTED` (mocked GitHub/OSV) | AST zero-subprocess invariant enforced; XSS-safe README docs tested in Chromium |
| AI Task Planning, Patch Integrity & Coding Agent Adapter | `E2E TESTED` (`test_coding_agent.py`, `test_vercel_sandbox_and_hardening.py`, Playwright) | Symlink (`120000`), executable (`100755`), >256 KiB, empty-edit, out-of-scope & protected-path patches rejected |
| Vercel Sandbox Control Plane (`ADR-0008`) | `UNIT TESTED` + `INTEGRATION TESTED` (TS + Python contract tests) / `OWNER ACTION REQUIRED` (live microVM execution needs Vercel OIDC/`VERCEL_*` + `SANDBOX_RUNNER_TOKEN`) | `@vercel/sandbox@5.1.0` async detached protocol verified against SDK types & HTTP contract; no snapshot persistence |
| Hobby Usage Quotas & `FREE_TIER_MODE` | `INTEGRATION TESTED` (`test_vercel_sandbox_and_hardening.py`, migration `0007`) | Local ledger circuit breaker + stale workspace recovery; see `docs/deployment/resource-budget.md` |
| Human Approval Gate & Draft PR Workflow | `E2E TESTED` (`test_stages_6_8_and_ops.py`, Playwright) | Exact `patch_sha256` bound in single PR write gateway (`github_pr_service.py`) |
| Retention Cleanup & Accountability Preservation | `INTEGRATION TESTED` (`_run_retention_cleanup`) | Never deletes tasks with `TaskApproval` or `ContributionPullRequest` rows |
| Readiness Probe (`/ready`), Rate Limits (`T6`), Log Redaction | `INTEGRATION TESTED` (`RateLimitMiddleware`, `redact_secrets`) | `/health` & `/ready` exempt; secrets masked before persistence/display |
| PostgreSQL Job Queue & Worker | `INTEGRATION TESTED` (`test_stages_6_8_and_ops.py`, `worker.py`) | Interactive degraded mode `POST /api/v1/jobs/run-next` works cleanly on Render Free |
| Live Neon Backup/Restore Drill | `OWNER ACTION REQUIRED` | Runbook ready at `docs/runbooks/database-recovery.md` |

## 3. Known Limitations & Owner Actions Required Before Production GO

1. **Merge & Deploy Latest Code:** `https://oss-contributor-ai-api-docker.onrender.com` currently serves an older pre-auth baseline. Merge the integration PR and redeploy both Render (`services/api`) and Vercel (`apps/web`).
2. **Production Auth & Secrets (`OWNER ACTION REQUIRED`):** Provision `AUTH_REQUIRED=true`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_OAUTH_REDIRECT_URI`, `FRONTEND_URL`, and `TOKEN_ENCRYPTION_KEY` on Render so production saved opportunities and writes are authenticated per user. Also set `ADMIN_GITHUB_USER_IDS` (the owner's **numeric** GitHub id; admin is no longer granted by login, and with it unset nobody is admin) and `RATE_LIMIT_TRUSTED_PROXY_HOPS=1` (otherwise every user behind Render's proxy shares one rate-limit bucket).
3. **Vercel Sandbox Live Credentials & Smoke Test (`OWNER ACTION REQUIRED`):** Set identical random `SANDBOX_RUNNER_TOKEN` on Vercel + Render, set `SANDBOX_PROVIDER=vercel` and `SANDBOX_RUNNER_URL=https://oss-contributor-ai.vercel.app` on Render, ensure Vercel OIDC (or `VERCEL_TOKEN`, `VERCEL_PROJECT_ID`, `VERCEL_TEAM_ID`) is configured on Vercel, then run a live dry-run sandbox validation (`docs/deployment/vercel-sandbox.md`). Note: Live Vercel Sandbox microVM execution could not be verified without owner Vercel credentials.
4. **Vercel Hobby Commercial Restriction:** Vercel Hobby (including its 5 Active CPU hours/month Sandbox allowance) is restricted to **personal, non-commercial use**. Commercial deployment requires upgrading to a paid Vercel plan under explicit owner authorization.
5. **Render Free Worker Sleep Behavior:** Render Free does not provide free always-on background workers without inactivity spin-down limits. Scheduled background jobs work interactively via `POST /api/v1/jobs/run-next` or externally via `python -m app.worker` when a worker host is available.
6. **Neon Backup/Restore Verification (`OWNER ACTION REQUIRED`):** Execute a non-destructive Neon recovery branch drill per `docs/runbooks/database-recovery.md`.

## GitHub contribution write permission

The GitHub OAuth application must request `public_repo` for public open-source contribution submission. Existing sessions authorized without that scope must reauthorize before setup can complete. The API reports `github_write_authorized`, gates ready Coding profiles, and checks the permission again before any fork, branch, commit, or PR write. Do not substitute a broad personal access token or store user tokens in agent prompts or logs.
