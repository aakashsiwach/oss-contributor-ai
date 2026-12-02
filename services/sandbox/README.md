# OSS Contributor AI — Isolated Sandbox Worker (Stage 5)

Dedicated execution worker boundary per `docs/architecture/adr/0006-sandbox-isolation.md` and `docs/architecture/adr/0008-vercel-sandbox-control-plane.md`.

## Free-tier runtime (Vercel Sandbox) vs dedicated VM worker

- **Primary free-tier runtime (`SANDBOX_PROVIDER=vercel`):** Ephemeral `@vercel/sandbox@5.1.0` microVMs invoked via the authenticated TypeScript control-plane adapter under `apps/web/app/vercel-sandbox/`.
- **Optional dedicated container runner (`SANDBOX_PROVIDER=legacy`):** The `Dockerfile` and `container_policy.py` in this directory define the `runsc`/gVisor hardened container arguments for self-hosted VM deployments.

## Security invariants

1. Never co-located inside the API host process or Render web dyno (`services/api` has zero direct container execution privileges).
2. Runs target code inside disposable containers (`runsc`/gVisor in production) with:
   - Non-root UID `65532:65532`
   - `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only` rootfs
   - `--network=none` default-deny egress (blocking `169.254.169.254` metadata and private subnets)
   - Bounded CPU, memory, PIDs (`--pids-limit=64`), disk (`tmpfs`), and wall-clock timeouts
   - Zero GitHub tokens, platform secrets, or Docker socket mounts inside task workspaces
