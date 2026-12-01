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
Render web services cannot run gVisor or nested containers. Stage 5 requires a dedicated runner host: a VM with gVisor (e.g. a small cloud VM), a managed microVM service (e.g. Fly Machines, or an E2B-style hosted sandbox), or Kubernetes with gVisor RuntimeClass. **Owner decision needed** on platform and budget before Stage 5 deployment. Development and tests can use local Docker with the same security options for interface testing only. That is not sufficient as an isolation claim.

## Consequences
Isolation claims must be backed by hostile-repository tests: fork bombs, disk fill, network egress, metadata access, attempted privilege escalation. These tests are a Stage 5 exit requirement.
