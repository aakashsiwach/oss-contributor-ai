# Free-Tier Production Architecture

OSS Contributor AI operates strictly within zero-paid-infrastructure tiers unless explicitly authorized by the project owner.

## Service topology

```mermaid
flowchart LR
    Browser[User Browser] --> VercelUI[Vercel Hobby: Next.js UI]
    VercelUI -->|/vercel-sandbox/* Control Plane| VercelSandbox[Vercel Sandbox MicroVMs]
    VercelUI -->|NEXT_PUBLIC_API_BASE_URL| RenderAPI[Render Free: FastAPI Docker]
    RenderAPI -->|HTTPS + Bearer SANDBOX_RUNNER_TOKEN| VercelUI
    RenderAPI -->|PostgreSQL TLS| NeonDB[Neon Free PostgreSQL]
    RenderAPI -->|GitHub App / OAuth + REST| GitHub[GitHub API]
    RenderAPI -->|Dependency Check| OSV[OSV API]
```

## Free-tier components and constraints

| Layer | Hosting Tier | Hard Limits & Constraints | Implemented Safeguards |
|---|---|---|---|
| **Frontend & Control Plane** | Vercel Hobby (`apps/web`) | **Personal/non-commercial use only.** Function invocation timeout caps HTTP responses quickly. | Asynchronous detached Vercel Sandbox commands (`runCommand({ detached: true })`) return cmd IDs immediately (`< 2s`). |
| **Isolated Code Sandbox** | Vercel Sandbox Hobby (`@vercel/sandbox@5.1.0`) | Up to 4 vCPUs (`2048 MB`/vCPU), **45 min** max single session, up to 10 concurrent sandboxes, **5 Active CPU hours/month**, **420 GB-hrs/month** memory. Pauses creation on limit exhaustion. | Conservative DB quota ledger (`sandbox_usage_ledger`) with default 4h monthly Active CPU circuit breaker, 150 runs/mo, 30 runs/user/mo, 2 concurrent VMs, soft alerts at 75%. |
| **Backend API** | Render Free Docker (`services/api`) | `512 MB` RAM, 0.1 CPU, spins down after ~15 min inactivity (cold start ~30–60s), no nested containers or gVisor. | Python `3.12-slim` image runs Alembic and Uvicorn as unprivileged UID/GID `10001`; zero untrusted code executed in API; `GET /health` + `GET /ready` probes; sliding-window `RateLimitMiddleware`; fail-closed sandbox client. CI builds the image and asserts the runtime UID. The API `/ready` probe also reports a degraded authentication status when `AUTH_REQUIRED=false`; production deployments must set `AUTH_REQUIRED=true` and configure GitHub OAuth plus token encryption. |
| **Database** | Neon Free PostgreSQL | Limited storage & compute CU-hours; connection pool scale limits; basic retention/PITR constraints. | Normalized SQLAlchemy 2 schema + reversible Alembic migrations (`0001`–`0007`), bounded retention cleanup job (`retention_cleanup`). |
| **Background Worker** | On-demand interactive degraded mode (`POST /api/v1/jobs/run-next`) or optional worker (`python -m app.worker`) | Render Free **does not include free always-on background workers** without spin-down limits. | Persistent PostgreSQL job queue (`background_jobs`, ADR-0005) works cleanly both via standalone `worker.py` and user-triggered `POST /api/v1/jobs/run-next` in UI without silent drops. |

## Required separation & non-commercial notice

1. **No paid plan upgrades:** No autoscaling paid instances, Redis Cloud paid tiers, or dedicated cloud sandbox VMs are provisioned here.
2. **Vercel Hobby commercial term:** Vercel Hobby plans and their bundled Hobby Sandbox allowance are restricted to **personal, non-commercial use**. Commercial deployment requires upgrading Vercel (and optionally Render/Neon) after explicit owner approval.
3. **Fail-closed safety:** If `SANDBOX_RUNNER_URL` or `SANDBOX_RUNNER_TOKEN` is unset, code execution (`/execute`) and validation (`/validate`) return HTTP `503` instead of ever running repository code on Render.
