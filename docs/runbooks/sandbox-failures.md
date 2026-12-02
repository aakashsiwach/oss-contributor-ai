# Runbook: Sandbox Failures & Free-Tier Quota Exhaustion

## Failure modes & immediate diagnosis

| Symptom | Likely Cause | Action |
|---|---|---|
| `503` on `/execute` or `/validate` citing `SANDBOX_RUNNER_URL` | Fail-closed guard triggered cleanly because runner URL is unset | Configure `SANDBOX_RUNNER_URL` & `SANDBOX_RUNNER_TOKEN` on Render and Vercel, or verify `/ready`. |
| `503` from `/vercel-sandbox/health` | `SANDBOX_RUNNER_TOKEN` missing on Vercel deployment | Set `SANDBOX_RUNNER_TOKEN` in Vercel Project Settings -> Environment Variables and redeploy. |
| `502` / `401` when calling Vercel adapter | Token mismatch between Render and Vercel, or expired `VERCEL_OIDC_TOKEN` / `VERCEL_TOKEN` | Re-sync `SANDBOX_RUNNER_TOKEN` across Render & Vercel; verify Vercel OIDC or `VERCEL_TOKEN` + `VERCEL_PROJECT_ID` + `VERCEL_TEAM_ID`. |
| `429` citing `Free-tier circuit breaker` | Conservative monthly Active CPU (`14,400,000 ms` = 4h) or run limit reached in `sandbox_usage_ledger` | Check `GET /api/v1/sandbox/quota` and Vercel Dashboard Hobby usage. Do **not** blindly raise limits above 5 Active CPU hrs/month on Hobby. Wait for next UTC month reset (`YYYY-MM`) or clean orphaned `"running"` workspace rows. |
| `Command exceeded sandbox polling timeout` (`exit_code: 124`) | Test command hung or exceeded `SANDBOX_MAX_POLL_SECONDS` | Inspect workspace logs (`GET /api/v1/sandbox/workspaces/{id}`); verify task commands don't spawn blocking watch-mode runners (`vitest` without `run`). |
| Workspace `cleanup_status: cleanup_failed` | Network error during `/stop` | Retry `POST /api/v1/sandbox/workspaces/{id}/destroy` via API or stop sandbox directly in Vercel Dashboard. |

## Reconciling stuck active sandboxes
If a worker crashes mid-validation leaving a `sandbox_workspaces` row in `status="running"`, concurrency caps (`max_concurrent_sandboxes=2`) can block new runs:
1. Inspect `GET /api/v1/sandbox/workspaces` for rows stuck in `status="running"`.
2. Call `POST /api/v1/sandbox/workspaces/{id}/destroy` — this calls Vercel `/stop`, marks the DB row `status="destroyed"`, and frees the concurrency slot cleanly.
