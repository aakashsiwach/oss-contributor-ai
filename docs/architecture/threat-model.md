# Threat Model — OSS Contributor AI

Status: **v1 draft for review (2026-12-02, Claude)**. Covers the full target architecture in `docs/roadmap.md`. "Status" columns state what is **implemented and tested today** versus planned. Re-review this document whenever a stage adds a component or a trust boundary.

## 1. Assets

| Asset | Why it matters |
|---|---|
| User GitHub tokens (access/refresh) | Can act as the user on GitHub. Write scopes (Stage 7) could push code or open PRs in the user's name. |
| Platform secrets (`GITHUB_CLIENT_SECRET`, `TOKEN_ENCRYPTION_KEY`, DB URL, model API keys) | Compromise of all users, or financial cost |
| User data (saved opportunities, preferences, approvals, audit log) | Privacy and integrity, plus the accountability record for approvals |
| Generated patches and PRs | Reputation of the user and the platform with maintainers; the supply chain of target projects |
| Compute (sandbox hosts, model spend) | Abuse leads to cost and to the host being used for attacks |

## 2. Actors

- **User:** authenticated and trusted for their own data only.
- **Anonymous internet client:** can reach the public API.
- **Malicious target repository:** code, build scripts, README/CONTRIBUTING, issue text and comments, and dependency manifests are all **attacker-controlled input**.
- **Model/agent output:** treated as untrusted. It can be steered by prompt injection from repository content.
- **Upstream services (GitHub, model providers):** trusted for transport, but their responses are validated.

## 3. Trust boundaries

```
Browser ──(1)── Frontend (Vercel) ──(2)── API (Render) ──(3)── PostgreSQL
                                         │  ├──(4)── GitHub API
                                         │  ├──(5)── Model provider
                                         │  └──(6)── Job queue/worker ──(7)── Disposable sandbox ──(8)── network allowlist
```

## 4. Threats and mitigations (STRIDE)

| # | Boundary | Threat | Mitigation | Status |
|---|---|---|---|---|
| T1 | 2 | **Unauthenticated access to user data and writes**: anyone can list, add or delete saved opportunities | GitHub sign-in, per-user ownership, `401`/`404` for foreign records | **Implemented and tested** (`tests/test_auth.py`); **still OPEN in production** until deployed with `AUTH_REQUIRED=true` (blockers B-1/B-2) |
| T2 | 2 | CSRF against cookie-authenticated writes | `SameSite` cookie, Origin allowlist, required custom header on `POST`/`DELETE` | **Implemented and tested** |
| T3 | 2 | OAuth login CSRF, code injection, open redirect | `state` + PKCE S256; fixed allowlisted post-login redirect | **Implemented and tested** (state in an encrypted 10-minute cookie) |
| T4 | 3 | Token theft from the database | Tokens encrypted with AEAD and a key from the environment; key never stored in the database; multi-key rotation | **Implemented and tested** (Fernet/MultiFernet) |
| T5 | all | Secrets in logs or error responses | DB errors logged by type only; generic error bodies; tests assert no leakage | **Implemented** (`app/errors.py`, `tests/test_reliability.py`) |
| T6 | 2 | Request flooding / oversized payloads (DoS, cost) | 64 KiB body cap; strict validation; pagination caps; per-user and per-IP rate limits | **Implemented and tested** (`MaxBodySizeMiddleware` + sliding-window `RateLimitMiddleware` returning `429` + `Retry-After`) |
| T7 | 4 | GitHub search qualifier injection via filters | Strict patterns; filters appended as validated qualifiers | **Implemented** (`app/search_filters.py`) |
| T8 | 4 | GitHub rate-limit exhaustion affecting all users | Upstream 429 surfaced with `Retry-After`; per-user tokens after auth; caching | Partial |
| T9 | 4/7 | **SSRF**: user- or repo-supplied URLs make the server fetch internal resources | Only `https://github.com/{owner}/{repo}`-shaped inputs are accepted; repository fetches go through the GitHub API by owner/name/SHA, never by arbitrary URL | URL validation **implemented**; fetcher planned (ADR-0004) |
| T10 | 7 | **Malicious repository code runs on the host** (build scripts, tests, git hooks, package install scripts) | Inspection & PR patching never execute subprocesses (`test_zero_subprocess_security_invariant`); execution only via remote sandbox runner (ADR-0006) | **API guard & AST test implemented** (`tests/test_contexts_api.py`); live gVisor sandbox host provisioning pending |
| T11 | 7 | Sandbox escape or host compromise | Ephemeral Vercel Sandbox microVMs (`@vercel/sandbox@5.1.0`, `ADR-0008`) or optional gVisor VM (`ADR-0006`), no Docker socket, non-root execution, secret env stripping, bounded CPU/memory/timeout/quotas | **Adapter, quota ledger & policy controls implemented & tested** (`apps/web/app/vercel-sandbox/`, `sandbox_provider.py`, `services/sandbox/container_policy.py`); live Hobby secret provisioning pending owner action |
| T12 | 8 | Sandbox used for attacks or exfiltration (crypto mining, scanning, reaching cloud metadata at 169.254.169.254) | Default `"deny-all"` egress; optional curated registry allowlist blocking RFC1918, loopback, `::1/128`, `0.0.0.0`, link-local `169.254.0.0/16` / `fe80::/10` | **Implemented & tested in TypeScript & Python policy suites** (`adapter.test.ts`, `test_sandbox_and_validation.py`) |
| T13 | 5/6 | **Prompt injection** from README, issues or code steers the agent: leaks secrets, widens scope, writes malicious code | Secrets never enter prompts or sandbox; scoped task plan; patch deletion/modification path checks (`coding_agent.py`); mandatory human review; content marked as untrusted data | **Implemented & tested** (`app/task_planner.py`, `app/coding_agent.py`, `app/repo_inspector.py`) |
| T14 | 4 | Unapproved GitHub write (fork, push, PR) | Server-side `TaskApproval` record bound to exact `patch_sha256`, re-checked inside single write gateway immediately before every write; `draft=True`; no auto-merge; audit event per write | **Implemented & tested** (`app/github_pr_service.py`, `tests/test_stages_6_8_and_ops.py`) |
| T15 | 3 | Approval or audit tampering and repudiation | Append-only `task_audit_events` & `task_approvals` tables; approvals reference user, timestamp, and SHA-256 digest | **Implemented & tested** (`models.py`, migration `0006`) |
| T16 | supply chain | Compromised Python/Node dependency | Pinned versions, lockfiles, dependency audit | **Python `pip-audit` clean** (`cryptography>=50`, `pytest>=9.0.3` upgraded); CI runs `pip-audit --skip-editable` and `npm audit` advisory (`postcss` / `zod` upstream advisories documented in `docs/production-readiness.md`) |
| T17 | 2 | CORS misconfiguration exposing credentials | Explicit origin list; never `*` with credentials | **Implemented & tested** |
| T18 | 3 | Data loss or corruption | Reversible migrations (`0001`–`0006`); retention cleanup job; backup + restore drill | **Migrations & retention tested**; live PostgreSQL backup/restore drill pending |
| T19 | 7 | Resource-exhaustion cost from runaway agents | Per-task token/time/retry budgets, daily task quota, duplicate active issue guard, global queue concurrency/cancellation | **Implemented & tested** (`task_store.py`, `job_queue.py`) |

## 5. Security requirements that later stages must meet

1. No code from a target repository executes outside a sandbox meeting T11/T12. CI must contain a test that fails if the inspection path invokes a subprocess.
2. GitHub write calls go through one module that requires a valid approval and records an audit event; any other path to a write is a review-blocking defect.
3. The sandbox and model prompts never receive platform secrets or user tokens.
4. Every new endpoint declares its auth requirement and has a test for unauthenticated and cross-user access.

## 6. Open risks requiring owner decision

- **T1:** production is publicly writable until auth ships (coordination blocker B-1).
- Sandbox hosting: Render web services cannot run nested containers or gVisor. Stage 5 needs a host that supports them (see ADR-0006).
