# ADR-0006: Disposable sandbox isolation model

- **Status:** Proposed. Needs owner decision on the hosting platform.
- **Date:** 2026-12-02

## Context
Stages 4–5 run untrusted code: dependency installation, tests, linters and the coding agent's commands. Plain Docker shares the host kernel, and a container escape compromises the host and every secret on it (threats T10–T12, T19).

## Decision (target)
- **Runtime:** gVisor (`runsc`) or Firecracker microVMs. A shared-kernel `runc` container alone is **not** acceptable for untrusted code.
- **Per task:**
  - a fresh sandbox from a pinned image, destroyed afterwards;
  - non-root user, read-only root filesystem, size-capped writable workspace;
  - all capabilities dropped, seccomp default profile, `no-new-privileges`;
  - CPU, memory, PID and disk quotas; a wall-clock timeout.
- **Never present in the sandbox:** the Docker socket, host mounts, platform secrets, user tokens, cloud credentials.
- **Network:** default-deny egress. An optional allowlisted egress proxy for package registries during dependency install, then no network while tests run. Link-local (cloud metadata), private and host ranges are blocked.
- **Control plane:** the orchestrator talks to a sandbox runner service over an authenticated API. The API service never runs containers itself.
- Logs, exit codes and diffs are captured as artifacts, size-capped and secret-scanned before storage.

## Hosting implication
Render web services cannot run gVisor or nested containers. For free-tier deployments, **[ADR-0008](0008-vercel-sandbox-control-plane.md)** adopts **Vercel Sandbox** (`@vercel/sandbox@5.1.0` ephemeral microVMs) via an authenticated control-plane adapter under `apps/web/app/vercel-sandbox/`. Self-hosted VM deployments can alternatively run a gVisor (`runsc`) worker with `SANDBOX_PROVIDER=legacy` using `services/sandbox/container_policy.py`.

## Consequences
Isolation claims must be backed by hostile-repository tests: fork bombs, disk fill, network egress, metadata access, attempted privilege escalation. These tests are a Stage 5 exit requirement.
