# Runbook: Sandbox Failures & Free-Tier Quota Exhaustion

## Failure modes & immediate diagnosis

| Symptom | Likely Cause | Action |
|---|---|---|
| `503` on `/execute` or `/validate` citing `SANDBOX_RUNNER_URL` | Fail-closed guard triggered cleanly because runner URL is unset | Configure `SANDBOX_RUNNER_URL` & `SANDBOX_RUNNER_TOKEN` on Render and Vercel, or verify `/ready`. |
| `503` from `/vercel-sandbox/health` | `SANDBOX_RUNNER_TOKEN` missing on Vercel deployment | Set `SANDBOX_RUNNER_TOKEN` in Vercel Project Settings -> Environment Variables and redeploy. |
| `502` / `401` when calling Vercel adapter | Token mismatch between Render and Vercel, or expired `VERCEL_OIDC_TOKEN` / `VERCEL_TOKEN` | Re-sync `SANDBOX_RUNNER_TOKEN` across Render & Vercel; verify Vercel OIDC or `VERCEL_TOKEN` + `VERCEL_PROJECT_ID` + `VERCEL_TEAM_ID`. |
| `429` citing `Free-tier circuit breaker` | Conservative monthly Active CPU (`14,400,000 ms` = 4h) or run limit reached in `sandbox_usage_ledger` | Check `GET /api/v1/sandbox/quota` and Vercel Dashboard Hobby usage. Do **not** blindly raise limits above 5 Active CPU hrs/month on Hobby. Wait for next UTC month reset (`YYYY-MM`) or clean orphaned `"running"` workspace rows. |
| `Command exceeded sandbox polling timeout` (`exit_code: 124`) | Test command hung or exceeded `SANDBOX_MAX_POLL_SECONDS` | Inspect workspace logs (`GET /api/v1/sandbox/workspaces/{id}`); verify task commands don't spawn blocking watch-mode runners (`vitest` without `run`). |
| `422` on `/validate`: `Dependencies could not be installed` | Missing tool in the image, blocked host, stale lockfile, or `SANDBOX_INSTALL_TIMEOUT_SECONDS` reached (`exit code 124`) | Read the end of the workspace log. See "Dependency installation" in `docs/deployment/vercel-sandbox.md`. The patch is kept, so validate again after fixing the cause. |
| Workspace `cleanup_status: cleanup_failed` | Network error during `/stop` | Retry `POST /api/v1/sandbox/workspaces/{id}/destroy` via API or stop sandbox directly in Vercel Dashboard. |

## Reconciling stuck active sandboxes
If a worker crashes mid-validation leaving a `sandbox_workspaces` row in `status="running"`, concurrency caps (`max_concurrent_sandboxes=2`) can block new runs:
1. Inspect `GET /api/v1/sandbox/workspaces` for rows stuck in `status="running"`.
2. Call `POST /api/v1/sandbox/workspaces/{id}/destroy` — this calls Vercel `/stop`, marks the DB row `status="destroyed"`, and frees the concurrency slot cleanly.


## Redis and distributed rate-limit failures

- Check `GET /ready`. The `redis` check is `ok` only when the configured Redis endpoint responds to a live ping.
- If `REDIS_URL` is configured but Redis is unavailable, the API returns `503` for requests requiring distributed rate limiting. It does **not** silently switch to per-process buckets.
- Verify the Render service's `REDIS_URL`, TLS scheme (`rediss://` for TLS endpoints), credentials, allowed network access, and provider connection limits. Never paste the full URL into logs or tickets.
- If `REDIS_URL` is intentionally absent, `/ready` reports Redis as `unconfigured` and the API uses process-local limits. This mode is suitable only for a single API instance, not horizontally scaled production.
- GitHub primary/secondary rate-limit responses publish a shared per-user cooldown scoped to the authenticated token. Background jobs are deferred using GitHub's `Retry-After` (delta-seconds or HTTP-date) or `X-RateLimit-Reset`; rate-limit deferrals do not consume application retry attempts. Cooldown keys must have an expiry. If a legacy/orphaned key is found without a TTL, the client repairs it with a bounded 60-second expiry instead of pausing that token indefinitely. Reloading the browser does not clear GitHub's upstream quota or the shared Redis cooldown; inspect `/ready`, wait for the reset, and retry the queued job after the cooldown.

## Sandbox cleanup verification

- The Vercel adapter attempts sandbox deletion even if the stop request fails.
- A stop response with `cleanupVerified: false` or a `502` from the adapter means deletion could not be verified. Do not treat the workspace as cleaned or assume the concurrency slot is safe to reuse.
- Retry the destroy endpoint and inspect the Vercel Sandbox dashboard for the named sandbox. Preserve the original execution error when investigating a run that also had a cleanup failure.
