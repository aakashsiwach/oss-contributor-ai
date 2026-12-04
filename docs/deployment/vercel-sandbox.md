# Vercel Sandbox Integration & Deployment Guide

This guide configures the Option A control-plane adapter ([ADR-0008](../architecture/adr/0008-vercel-sandbox-control-plane.md)) connecting `services/api` (Render Free) to `@vercel/sandbox@5.1.0` microVMs hosted on the `apps/web` Vercel project.

## Architecture recap

- **Node.js App Router adapter (`apps/web/app/vercel-sandbox/`):**
  - `GET /vercel-sandbox/health`
  - `POST /vercel-sandbox/sandboxes`
  - `GET /vercel-sandbox/sandboxes/[name]`
  - `POST /vercel-sandbox/sandboxes/[name]/commands`
  - `GET /vercel-sandbox/sandboxes/[name]/commands/[cmdId]`
  - `POST /vercel-sandbox/sandboxes/[name]/commands/[cmdId]` (`cancel`)
  - `POST /vercel-sandbox/sandboxes/[name]/files`
  - `POST /vercel-sandbox/sandboxes/[name]/stop`
- All routes live outside `/api/:path*` so `apps/web/next.config.ts` API proxy rewrites never hijack them.
- **Snapshots & persistence disabled for free-tier safety:** `sandbox.snapshot()` and `persistent: true` are never called so zero snapshot storage fees accumulate. Ephemeral sandboxes are explicitly stopped and deleted (`cleanup_verified`) after each validation run.
- **Render worker sleep resilience:** `reconcile_stale_workspaces` automatically recovers any `"running"` workspace records orphaned by process restarts once past session TTL so concurrency slots never permanently wedge.
- Each handler exports `export const runtime = "nodejs"` and authenticates incoming requests from Render using constant-time `Authorization: Bearer <SANDBOX_RUNNER_TOKEN>`.

## Environment variables

### On Vercel (`apps/web`)
| Variable | Purpose | Notes |
|---|---|---|
| `SANDBOX_RUNNER_TOKEN` | Shared random bearer secret (`>= 32` bytes hex/base64) authenticating Render API requests | Fail-closed (`503`) if omitted. |
| `VERCEL_OIDC_TOKEN` | Native short-lived OIDC token auto-injected on Vercel deployments (when OIDC enabled) | Preferred zero-static-secret authentication for `@vercel/sandbox`. |
| `VERCEL_TOKEN`, `VERCEL_PROJECT_ID`, `VERCEL_TEAM_ID` | Fallback explicit credentials when running outside Vercel OIDC | Keep strictly server-side; never expose with `NEXT_PUBLIC_`. |
| `VERCEL_SANDBOX_IMAGE` | Pinned image default (`vercel/sandbox/universal`) | Must be `vercel/sandbox/*` or SHA-256 digest-pinned. |

### On Render (`services/api`)
| Variable | Purpose | Example |
|---|---|---|
| `SANDBOX_PROVIDER` | Force provider selection | `vercel` |
| `SANDBOX_RUNNER_URL` | Origin (or origin + `/vercel-sandbox`) of Vercel frontend | `https://oss-contributor-ai.vercel.app` |
| `SANDBOX_RUNNER_TOKEN` | Exact matching bearer secret generated above | *(secret)* |
| `SANDBOX_MONTHLY_CPU_LIMIT_MS` | Conservative Hobby circuit breaker (`ms`) | `14400000` (4h < 5h Hobby cap) |
| `SANDBOX_MONTHLY_RUN_LIMIT` | Monthly run cap across users | `150` |
| `SANDBOX_USER_MONTHLY_RUN_LIMIT` | Per-user monthly run cap | `30` |
| `SANDBOX_MAX_CONCURRENT` | Concurrent active microVMs cap | `2` |
| `SANDBOX_SESSION_TIMEOUT_SECONDS` | Per-sandbox TTL (`<= 2700` Hobby max) | `1800` |

## Security invariants enforced

1. Default egress policy is `"deny-all"`. Temporary dependency mode (`registries`) allows only `registry.npmjs.org`, `pypi.org`, `files.pythonhosted.org`, and `github.com` while blocking `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `127.0.0.0/8`, `::1/128`, `169.254.0.0/16`, and `fe80::/10`, and switches back to `"deny-all"` before tests run.
2. Secret env keys (`GITHUB_*`, `VERCEL_OIDC*`, `*TOKEN*`, `*SECRET*`, `DATABASE_URL`) are stripped from every command payload.
3. Paths are constrained strictly to relative workspace paths or `/vercel/sandbox/...` (`..`, `%2e%2e`, backslashes, null bytes rejected).
4. Destructive executables (`sh`, `bash`, `curl`, `wget`, `nc`, `sudo`, etc.) and shell metacharacters are rejected prior to `runCommand`.

## Smoke verification checklist (after owner provisions secrets)

1. Run `python scripts/verify_live_deployment.py --verify-sandbox` (with `SANDBOX_RUNNER_TOKEN` in environment) to automatically confirm frontend `200`, API `/health` & `/ready` (`database`, `auth`, `sandbox`), fail-closed `401` on `/api/v1/opportunities`, `/vercel-sandbox/health`, and a single ephemeral `"deny-all"` sandbox creation/stop lifecycle.
2. Or manually verify:
   - `curl -H "Authorization: Bearer $SANDBOX_RUNNER_TOKEN" https://oss-contributor-ai.vercel.app/vercel-sandbox/health` — confirm HTTP `200`, `credentials_configured: true`.
   - `GET https://oss-contributor-ai-api-docker.onrender.com/ready` — confirm `database.status == "ok"`, `sandbox.status == "ok"`, `sandbox_provider == "vercel"`, `free_tier_mode == true`.


## Repository source provenance

Every sandbox Git source must use a credential-free HTTPS URL identifying exactly one
GitHub owner/repository path and a full 40-character commit SHA. Branch names, tags,
abbreviated SHAs, URL userinfo, query strings, fragments, encoded path separators,
and extra path segments are rejected. This keeps the sandbox checkout tied to the
commit inspected by the workflow and prevents credentials from being embedded in clone
URLs. The source depth must be a finite integer and is clamped to the supported range.
