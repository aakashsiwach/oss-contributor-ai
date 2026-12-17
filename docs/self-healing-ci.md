# Self-repository CI monitoring and bounded repair

## Overview

CI monitoring is an explicit per-user opt-in. It scans only repositories whose GitHub owner login matches the connected account, checks recent Actions runs on each default branch, and persists run snapshots through the existing `github_build_runs` history.

The monitor uses the existing PostgreSQL `BackgroundJob` queue and worker. It does not require a second queue, Redis, a new service, or a paid scheduler. The long-running worker calls the scheduler every poll; the authenticated `POST /api/v1/jobs/worker-tick` endpoint also enqueues due scans for deployments using the GitHub Actions worker tick.

## Preferences

The existing `GET/PUT /api/v1/preferences` contract includes:

- `ci_monitor_enabled` — default `false`; explicit opt-in to recurring monitoring.
- `ci_monitor_cron` — five-field UTC cron, default `30 17 * * *` (11:00 PM IST); minimum six-hour interval.
- `ci_repair_enabled` — default `false`; only meaningful when monitoring is enabled.

The monitor does not enroll existing users automatically. Disabling monitoring prevents new scheduled jobs; already queued jobs re-check the preference before scanning.

## Scan and repair behavior

Each scan is bounded to 100 owned repositories, five recent default-branch runs per repository, four concurrent GitHub requests, 100 jobs per failed run, at most 40 failed-job log downloads per scan, and ten repair candidates per scan. Failed job logs are downloaded only for diagnosis, redacted before use, bounded, and excluded from scan job results. Raw log text is not included in the scan job result.

Failure categories are deterministic and conservative: `code_or_test`, `dependency`, `transient_infrastructure`, `permissions_or_workflow`, and `unknown`. Only code/test and dependency failures are eligible for a repair workflow. Uncertain, transient and permissions/workflow failures remain diagnostic-only.

When repair is enabled, `AI_MODE` is active, and a disposable sandbox runner is configured, the worker creates a pinned CI-repair task and starts the existing eight-stage contribution workflow. The Discover stage revalidates that the source run is still failed and that its head SHA is still the latest commit on the default branch. Qualify accepts only the allowed deterministic failure classes. Planning, coding, testing, patch validation, audit, review and PR submission reuse the existing workflow implementation.

CI-generated repair workflows inherit the connected owner's validated Coding profile submission policy. When that profile is explicitly configured as `autonomous_pr_submission`, has the required repository-read capability, provider validation and GitHub write scope, the worker records a policy-bound approval for the exact validated patch and submits a draft PR without a per-task approval pause. If the profile is absent, disabled, stale, or configured for `review_before_submit`, the workflow pauses for review. This does not bypass patch validation, sandbox isolation, repository write scopes, required checks, or the audited Stage 7 gateway. PRs are never auto-merged. If AI mode, sandbox configuration, GitHub permissions, quotas, or provider configuration are unavailable, the monitor remains read-only or records the blocked repair state.

Issue-triggered workflows already use the same Coding profile autonomy policy. Their PR description includes `Closes #issue-number`, so GitHub closes the linked issue only when the PR is merged; creating a PR alone does not mark the issue resolved.

## MCP tools

- `get_ci_monitor_status()` — requires `ci:read`; returns opt-in state, schedule and bounded recent scan summaries.
- `trigger_ci_health_scan()` — requires `workflow:run`; queues one immediate scan only when monitoring is enabled, reuses an active scan, and applies a 15-minute successful-scan cooldown.

The existing `get_repository_health(repository, run_limit)` remains a live read-only diagnostic for any repository the account can access. The scheduled monitor is stricter and scans only personally owned repositories.

## Operational requirements

- Production recurring scans require the existing background worker to be running, or the scheduled GitHub Actions worker-tick to reach the API.
- Run the migration to revision `0027` before deploying the new API.
- Configure `AI_MODE`, a per-user validated provider and the existing sandbox runner only if repair is desired. No platform-wide model key is added.
- Monitor `ci_health_scan` jobs and generated CI repair tasks in the Operations workspace.
- A draft PR is the terminal automated write. Maintainers decide whether to merge it.
