# ADR-0008: Vercel Sandbox Control-Plane Adapter and Free-Tier Isolation Boundary

- **Status:** Proposed (implementation ready for owner secret provisioning)
- **Date:** 2026-12-02
- **Supersedes (hosting boundary):** The "Owner decision needed on platform and budget" hosting blocker in [ADR-0006](0006-sandbox-isolation.md) for free-tier production deployments, while retaining all ADR-0006 isolation invariants.

## Context

`services/api` is deployed on **Render Free Docker** (`services/api/Dockerfile`), which cannot run nested containers, gVisor (`runsc`), or Docker daemons. Running untrusted repository code (dependency installs, test suites, coding agents) directly in the API process would expose database credentials, `TOKEN_ENCRYPTION_KEY`, `GITHUB_CLIENT_SECRET`, and session tokens (Threats `T10`–`T12`, `T19`).

Meanwhile, the project operates under a **strict zero-paid-infrastructure constraint** (Vercel Hobby, Render Free, Neon Free PostgreSQL). **Vercel Sandbox** (`@vercel/sandbox@5.1.0`) provides ephemeral Linux microVMs (`Firecracker`-style isolated VMs) usable within Vercel Hobby limits:
- Up to `4` vCPUs (`2048 MB` RAM per vCPU), `45` minutes max single-session timeout, up to `10` concurrent sandboxes.
- **Monthly Hobby allowance:** `5` Active CPU hours/month and `420` GB-hours of memory/month, plus network transfer allowance. When Hobby sandbox usage reaches plan limits, Vercel pauses new sandbox creation rather than incurring automatic paid overages.
- **Commercial restriction:** Vercel Hobby (including Hobby Sandbox usage) is limited to **personal, non-commercial use**. Commercial operation requires upgrading to a paid Vercel plan under explicit owner authorization.

We evaluated three integration architectures between Python/FastAPI (`services/api` on Render) and `@vercel/sandbox`:
- **Option A — Dedicated authenticated TypeScript Vercel Control-Plane Adapter (`apps/web/app/vercel-sandbox/...`):** Next.js App Router Node.js route handlers (`export const runtime = "nodejs"`) running in the existing Vercel project using `@vercel/sandbox@5.1.0` with Vercel native OIDC auth (`VERCEL_OIDC_TOKEN`) or explicit token credentials (`VERCEL_TOKEN`, `VERCEL_PROJECT_ID`, `VERCEL_TEAM_ID`), authenticated from Render via constant-time Bearer `SANDBOX_RUNNER_TOKEN`.
- **Option B — Python HTTP client calling undocumented internal Vercel REST APIs directly:** Rejected — brittle, undocumented auth/session internals, bypasses SDK compatibility guarantees.
- **Option C — Node subprocess spawned inside the Render Python Docker container:** Rejected — bloats Render Free Docker (`512 MB` RAM limit), requires embedding long-lived Vercel PAT credentials in Render, and breaks clean Vercel OIDC boundary separation.

## Decision

Adopt **Option A** as the primary free-tier isolated sandbox control plane:

1. **Adapter Routes Outside `/api/*` Proxy:**
   Route handlers live under `apps/web/app/vercel-sandbox/...` (`runtime = "nodejs"`), avoiding collisions with `apps/web/next.config.ts` rewrites on `/api/:path*`.
2. **Asynchronous Detached Lifecycle (Hobby Function Timeout Safety):**
   - `POST /vercel-sandbox/sandboxes` creates the ephemeral microVM (`Sandbox.create({ source, image, timeout, resources, networkPolicy })`), optionally uploads files, and starts a detached command (`sandbox.runCommand({ ..., detached: true })`) returning in `< 2s`.
   - `POST /vercel-sandbox/sandboxes/[name]/commands` launches additional detached commands (`cmdId`).
   - `GET /vercel-sandbox/sandboxes/[name]/commands/[cmdId]` polls live command status/logs and microVM resource telemetry (`activeCpuUsageMs`, `totalDurationMs`, `memory`, `totalIngressBytes`, `totalEgressBytes`).
   - `POST /vercel-sandbox/sandboxes/[name]/commands/[cmdId]/cancel` (action payload or dedicated cancel route) sends `cmd.kill("SIGTERM")`.
   - `POST /vercel-sandbox/sandboxes/[name]/stop` stops and deletes the sandbox unconditionally and returns `cleanup_verified`.
   Long-running tests/builds stay inside the Vercel microVM rather than holding open serverless HTTP functions.
3. **Strict Authentication & Fail-Closed Configuration:**
   - Every control-plane request requires constant-time `Authorization: Bearer <SANDBOX_RUNNER_TOKEN>`.
   - If `SANDBOX_RUNNER_TOKEN` is unset on Vercel, the adapter returns HTTP `503` (never runs unauthenticated).
   - If `SANDBOX_RUNNER_URL` is unset in `services/api`, both `CodingAgent` execution and `ValidationEngine` fail closed with HTTP `503`.
4. **Network Isolation & Policy Enforcement:**
   - Default `networkPolicy` is `"deny-all"`.
   - Optional dependency-installation mode accepts only an explicit curated registry allowlist (npm, Yarn, PyPI, crates.io and the Go module proxy; see `ALLOWED_PACKAGE_DOMAINS`. `github.com` was removed on 2026-12-07 because it is not a registry and accepts uploads) combined with `subnets.deny` blocking RFC 1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), loopback (`127.0.0.0/8`, `::1/128`), and cloud metadata/link-local ranges (`169.254.0.0/16`, `fe80::/10`), then switches to `"deny-all"` via `sandbox.updateNetworkPolicy("deny-all")` before test execution.
   - Untrusted repo commands are filtered against shell metacharacters, network fetchers, and traversal/symlink escape vectors; rootfs secrets, GitHub tokens, and platform env vars are never passed into `Sandbox.create` or `runCommand`.
5. **Pinned Image & Conservative Quota Guardrails:**
   - Default runtime image is pinned (`vercel/sandbox/universal`, configurable via `VERCEL_SANDBOX_IMAGE`).
   - Database-backed quota ledger (`sandbox_usage_ledger`) tracks monthly active CPU milliseconds and sandbox runs across users and platform-wide Hobby thresholds (soft alert + hard circuit breaker at conservative headroom below Vercel's 5 Active CPU hours/month cap), keeping local accounting clearly labeled as advisory alongside authoritative Vercel dashboard/telemetry metrics.

## Consequences

- Untrusted code execution remains completely isolated from Render (`services/api`) and Vercel Next.js secret environment variables (Vercel Sandbox runs in its own ephemeral microVM without project deployment env vars).
- Existing legacy `SandboxRunnerClient` compatibility (`SANDBOX_PROVIDER=legacy`) is preserved behind the `SandboxProvider` protocol so standalone gVisor VMs remain drop-in replaceable later.
- Local and CI testing verify all auth, detached execution, cancellation, path/network policy, quota circuit-breaker, and error-recovery invariants against mockable `@vercel/sandbox` SDK boundaries; end-to-end live microVM smoke validation awaits owner provisioning of `SANDBOX_RUNNER_TOKEN` and Vercel OIDC/token bindings.
