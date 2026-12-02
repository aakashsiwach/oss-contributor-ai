# Resource Budget & Free-Tier Monthly Estimate

> **Important disclaimer:** Numbers below are **local application planning estimates**, **not** authoritative billing meters. Always verify actual usage on your Vercel Dashboard (Sandbox & Hobby usage), Render Dashboard, and Neon Console.

## Free-tier allowances vs configured circuit breakers (`FREE_TIER_MODE=true`)

| Resource | Provider Free Allowance | Application Guardrail Default | Soft Warning | Hard Action at Cap |
|---|---|---|---|---|
| **Vercel Sandbox Active CPU** | `5.0` hours/month (`18,000,000 ms`) | `14,400,000 ms` (`4.0` hrs, 20% safety buffer) | `75%` (`3.0` hrs) | HTTP `429` circuit breaker; zero new sandboxes |
| **Vercel Sandbox Memory-Hours** | `420` GB-hours/month | Pinned `vcpus=1` (`2 GB` RAM), `<= 1800s` TTL | Tracked via `sandbox_usage_ledger` | Stops before CPU cap exhausts memory-hours (`4h * 2GB = 8 GB-hrs` << `420 GB-hrs`) |
| **Vercel Sandbox Concurrency** | Up to `10` concurrent | `max_concurrent_sandboxes=2` | N/A | HTTP `429`; auto-reconciles stale runs past TTL |
| **Monthly Sandbox Runs** | Subject to CPU/memory/net caps | `150` platform runs/mo (`30`/user/mo) | `75%` (`112` runs) | HTTP `429` without burning task retry budgets |
| **Snapshot / Persistent Disk** | Limited / billed beyond plan | **Disabled (`0` calls to `sandbox.snapshot()` or `persistent=true`)** | Zero snapshot usage | N/A — ephemeral microVMs destroyed cleanly after validation |
| **Render Free API Service** | `750` free instance hours/month (`512 MB` RAM) | Single Docker service; cold-starts tolerated via `GET /ready` | N/A | Inactivity sleep after ~15 min; DB holds all durable state |
| **Neon Free PostgreSQL** | Free storage & compute hours | Normalized schema + bounded logs (`<= 8 KiB`) + safe retention cleanup | N/A | Retention excludes tasks with approvals or PRs |

## Realistic monthly workload estimate (personal / non-commercial hobby)

Assumptions per validated open-source contribution task:
- Validation commands (`npm test` / `pytest` / `ruff`): ~`20–60s` wall clock, ~`15,000–45,000 ms` Active CPU on 1 vCPU (`2 GB` RAM).
- **25 tasks/month:** `~0.10–0.31` Active CPU hours (`~6–18%` of our `4h` circuit breaker) and `< 1 GB-hour` memory.
- **100 tasks/month:** `~0.42–1.25` Active CPU hours (`~10–31%` of circuit breaker) and `~2.5 GB-hours` memory.
- **Heavier builds (`120s` Active CPU each) x 120 runs:** `~4.0` Active CPU hours -> hits our conservative local `14,400,000 ms` circuit breaker **before** reaching Vercel's `5.0`-hour Hobby limit.
