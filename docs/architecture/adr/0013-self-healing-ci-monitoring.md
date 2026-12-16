# ADR-0013: Self-repository CI monitoring and bounded repair

- **Status:** Accepted — implemented and merged in PR #120
- **Date:** 2026-12-16
- **Decision owners:** Repository owner / maintainers

## Context

PR #118 adds owner-only repository CI scanning and persisted run snapshots. PR #119 adds live, read-only MCP repository health diagnostics. The next capability is an opt-in recurring monitor that can diagnose and safely remediate CI failures without creating a parallel workflow engine or bypassing the existing contribution policy.

## Decision

Implement the capability as one integrated feature on a focused branch and one pull request. Reuse the existing FastAPI service, PostgreSQL-backed `BackgroundJob` queue, worker supervisor, per-user GitHub client, existing build-run snapshots, AI provider adapters, disposable sandbox provider, patch validation and audited GitHub draft-PR gateway.

The workflow is:

1. A signed-in owner explicitly enables CI monitoring and chooses bounded schedule/repair policy.
2. The worker enqueues an idempotent owner-scoped scan job and enumerates only repositories whose GitHub owner login matches the authenticated user.
3. The scan inspects bounded recent Actions runs on each default branch and persists metadata-only snapshots.
4. Failed runs are classified using bounded job/step/log evidence. Transient infrastructure failures are distinguished from actionable code/test failures; uncertain cases remain diagnostic-only.
5. If repair is enabled and the account has a usable AI provider, configured sandbox, required GitHub write scope and allowed autonomy policy, a repair attempt is planned and executed only in the disposable sandbox at the pinned commit.
6. The patch is independently checked for scope, secrets, formatting, tests and policy compliance. Failed or uncertain validation is not submitted.
7. Successful patches enter the existing approval/submission gateway. The result is a draft PR and the existing CI/review tracker follows it.
8. All attempts are bounded, idempotent, owner-scoped, auditable, cancellable and visible in the dashboard/MCP surface.

## Security and operational constraints

- Read-only monitoring remains available when AI, sandbox or GitHub write permissions are unavailable.
- Scheduled monitoring and repair are opt-in; no user is enrolled by default.
- The feature does not request or store broader credentials, expose tokens to models, or execute repository code in the API process/worker host.
- Repository files, workflow definitions, issue/PR text, logs and model output are untrusted input and cannot change platform policy.
- Existing sandbox egress/resource limits and patch validation remain mandatory.
- Existing GitHub write authorization and the task-bound digest approval gateway remain mandatory. The feature must not add a direct contents/branch/PR write path.
- No automatic merge is permitted. Maintainers retain merge authority.
- No new queue, microservice, Redis/Celery dependency, or mandatory paid infrastructure is introduced.
- Per-scan repository/run limits, concurrency, retry counts, model/sandbox budgets and retention are enforced server-side.

## Consequences

The implementation adds only the minimum persistence/configuration needed for explicit monitor preferences and repair evidence. Existing run snapshots and job infrastructure remain the source of truth for CI monitoring. AI repair remains optional; read-only health reporting does not depend on it. Production scheduling still requires an always-on worker host; the repository must report this deployment dependency honestly.

## Verification evidence and remaining production validation

- Owner-isolation, opt-in, schedule idempotency, scan bounds and queue recovery tests.
- Failure classification tests for transient, code/test, dependency, permission and unknown failures.
- Sandbox isolation, pinned-commit, path-scope, secret-scan, patch-digest and failed-validation tests.
- Authorization tests proving no write without required scope/approval and no merge operation exists.
- PR-head GitHub Actions run [#49729230132](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49729230132) passed web, API SQLite/PostgreSQL 16, and full-stack Chromium E2E; matching push run #49729223578 passed.
- Main-branch run [#49730738991](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49730738991) passed the same three jobs. Queue-drain run #49735716370 passed.
- A controlled non-production/live sandbox repair pilot remains outstanding and requires an owner-approved environment. CI success is not production verification.
