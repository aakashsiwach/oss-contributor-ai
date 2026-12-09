# Autonomous Public Issue Discovery

## Purpose

The Discover workspace now has a bounded scan that searches GitHub's public issue index and qualifies a small set of open, unassigned issues. It complements the existing manual repository/issue search; it does not replace the eight-stage contribution orchestrator.

## API

`POST /api/v1/github/discover`

Request:

```json
{
  "query": "good first issue",
  "language": "Python",
  "limit": 8,
  "updated_within_days": 180
}
```

- `query`: 2–120 characters; defaults to `good first issue`.
- `language`: optional language qualifier.
- `limit`: 1–10 candidates, default 8.
- `updated_within_days`: 1–365, default 180.

The endpoint uses the existing per-user GitHub client when a connected credential is available and otherwise uses anonymous public GitHub access. It never uses a server-wide personal access token.

## Qualification and ranking

1. Search GitHub for open issues, require `is:issue`, and add `no:assignee`.
2. Restrict the search to the requested update window and optional language.
3. Qualify each issue using the existing repository health, license, contribution-guide, issue-state, assignment, and competing-PR checks.
4. Run at most three qualification checks concurrently.
5. Rank by qualification score with small, explainable signals for contributor-friendly labels and discussion volume. Competing PRs reduce the score.
6. If qualification cannot be completed, return the candidate as `review` with score zero. Never promote unverified candidates to contribute-ready.

## User experience

The Discover workspace includes a scan panel with query/language inputs, progress and error states, ranked candidate cards, qualification reasons, duplicate-PR links, and save-to-opportunities actions. Candidates can be saved to the existing owner-scoped opportunity store and then inspected using the existing repository-context and task workflow.

## Safety boundary

- Discovery is read-only against GitHub.
- The scan does not clone repositories, execute code, create branches, or open pull requests.
- A `contribute` recommendation means the available discovery checks passed; it is not a submission authorization.
- The user must continue through the existing context, planning, isolated development, validation, and setup-time PR policy gates.
- No automatic merge is introduced.

## Verification

Unit coverage validates the bounded query, unassigned/open issue filters, positive ranking, and fail-closed handling when qualification is unavailable. Full API/web CI and deployed GitHub rate-limit behavior must be checked on the pull request; no local or production test result is claimed here.

## Follow-up

Recurring discovery and the first automatic candidate-to-workflow handoff now reuse
the PostgreSQL job queue and existing workflow state machine. Remaining work is to
verify the complete scheduled handoff against a live PostgreSQL worker, strengthen
failure/retry observability, and complete the production-like eight-stage E2E and
5–10 genuine upstream PR acceptance proof. No stage should be marked complete
without that evidence.


## Durable contribution handoff

The existing PostgreSQL job queue now supports a user-triggered scan-and-start action:

`POST /api/v1/jobs/discovery`

Example request:

```json
{
  "query": "good first issue",
  "language": "Python",
  "limit": 8,
  "max_tasks": 1,
  "selected_issue_urls": [
    "https://github.com/owner/repository/issues/123"
  ]
}
```

The endpoint requires a signed-in user and a ready Coding agent profile with `repository.read`. It enqueues a `scheduled_discovery` job; it does not run code in the request process.

The worker then:
1. Re-runs bounded discovery and qualification against GitHub.
2. Restricts processing to selected issue URLs when supplied.
3. Re-checks that the issue is still open, unassigned, not a pull request, and matches the GitHub issue ID.
4. Enforces the user's excluded-repository list and daily task limit.
5. Saves the opportunity, inspects the repository without executing its code, and persists a commit-pinned context.
6. Creates a single-issue task with bounded token/time/cost limits and explicitly treats issue text as untrusted.
7. Starts the existing eight-stage durable contribution workflow using the user's configured submission policy.

The handoff reconciles an already-created task after a worker retry and skips issues that already have a task/workflow. The workflow remains responsible for planning, sandbox development, validation, submission, and tracking. `review_before_submit` still pauses for user approval; `autonomous_pr_submission` uses the existing guarded PR gateway. Neither policy auto-merges.

This is a bounded user-triggered handoff (maximum two tasks per job), not yet a recurring cron scheduler. A worker must be running to process queued jobs. The dashboard action queues the selected top-ranked candidate; the worker re-qualifies it before doing anything.


## Autonomous public-repository discovery

The PostgreSQL worker can dispatch read-only discovery automatically for users
who enable the schedule in Operations and have completed GitHub authorization and
Coding-agent validation.

Each scheduled run:

1. Searches active, non-archived public repositories using up to three preferred
   languages and three preferred topics (or a broad active-repository query when
   no preferences are set).
2. Excludes repositories configured by the user.
3. Samples up to three open, unassigned issues labelled "good first issue",
   "help wanted", or "bug" from each of at most five repositories.
4. Reuses the existing qualification checks, including repository health, license,
   contribution guidance, issue assignment, and competing pull requests.
5. Saves repository and non-skipped issue opportunities to the user's saved
   opportunity list. The job result retains scores, recommendations, and reasons.

The schedule is a five-field cron expression interpreted in UTC and is limited to
one run per six-hour period. A unique user/cron-slot idempotency key prevents
multiple worker processes from enqueueing the same scheduled run. The worker must
be online for scheduled dispatch and execution; queued jobs remain durable while
it is offline.

**Automatic workflow handoff:** after a scheduled scan saves its ranked
candidates, the worker selects at most one highest-scoring candidate whose
recommendation is `contribute`. It enqueues a separate durable
`scheduled_discovery` job with an exact issue URL, repository scope, and one of
the supported contributor-friendly labels. The follow-up job re-runs issue
qualification, verifies the issue is still open and unassigned, checks repository
exclusions and duplicate tasks, inspects the repository at a pinned commit, and
starts the existing eight-stage workflow. If no candidate passes qualification,
no handoff job is created.

The handoff is idempotent per user and GitHub issue ID. Existing task/workflow
reconciliation, daily task quotas, bounded execution budgets, and the configured
Coding-agent autonomy policy remain authoritative. With `review_before_submit`,
the workflow waits at its review gate; with `autonomous_pr_submission`, the
existing guarded submission gateway may create a PR after validation. The
discovery worker itself does not create branches, commits, or PRs.

Recurring discovery and workflow handoff have separate opt-ins. The existing
schedule toggle controls discovery only. A second preference,
`autonomous_workflow_enabled`, defaults to false and must be enabled explicitly
before a scheduled scan may enqueue a contribution workflow. This prevents users
who previously enabled discovery-only scheduling from unexpectedly starting
coding workflows after an upgrade. The user's setup-time submission policy
continues to determine whether a contribution PR can be submitted autonomously.
No workflow or PR is automatically merged.

The scan is bounded to at most six repository search queries, five repositories,
and three issue candidates per repository. At most one workflow handoff is
queued per scan. GitHub rate limits are respected through the existing per-user
OAuth client and retry/backoff behavior.


## Scheduled worker dispatch

The PostgreSQL queue needs a process to claim jobs. For deployments without an
always-on worker service, the repository includes a GitHub Actions scheduler at
`.github/workflows/autonomous-worker.yml`. It runs every five minutes, can be
started manually, and runs after trusted worker/API changes are merged to
`main`. The database queue remains the source of truth; the scheduler does not
create a second queue or change the eight-stage workflow.

### Authentication and configuration

The scheduler uses GitHub Actions OpenID Connect (OIDC), not a copied,
long-lived repository secret:

1. The workflow requests a short-lived OIDC token with audience
   `oss-contributor-ai-worker`.
2. The API downloads GitHub's signing keys from the fixed
   `token.actions.githubusercontent.com` JWKS endpoint and verifies the RS256
   signature and token lifetime.
3. The API accepts only the immutable subject
   `repo:aakashsiwach@55450641/oss-contributor-ai@1479424293:ref:refs/heads/main`,
   the repository name and ID, the `main` ref, and the exact
   `.github/workflows/autonomous-worker.yml` workflow. Pull-request, fork,
   other-branch, and other-workflow tokens are rejected. This matches the
   immutable subject format used by this repository, created on 1 December 2026.
4. The workflow calls the current Docker API origin:
   `https://oss-contributor-ai-api-docker.onrender.com`.

The workflow has only `contents: read` and `id-token: write` permissions.
It serializes runs so scheduled ticks cannot overlap and cancel each other's
queue work. No GitHub Actions secret or repository variable is needed for the
worker trigger. If the Render API hostname changes, update the fixed origin in
the workflow file and keep it aligned with the API service.

The API still accepts `WORKER_TRIGGER_TOKEN` as an optional legacy bearer
fallback for trusted non-GitHub callers. It is no longer required by the
scheduled workflow, and the OIDC path does not depend on that environment
variable being copied into GitHub settings.

### Queue behavior and operational limits

Each tick runs stalled-workflow supervision, enqueues due discovery and PR
tracking work, then drains a bounded queue batch (five jobs by default; the
server clamps the configured batch size to 1–20). Repeated ticks advance the
durable workflow one job at a time. Existing per-user GitHub credentials,
Coding-agent profile, separate workflow-handoff opt-in, quotas, sandbox policy,
and setup-time PR submission policy remain authoritative. No PR is merged
automatically.

GitHub Actions scheduled workflows are best-effort and may start later than
their requested cron time. The API host and configured database, GitHub
authorization, model provider, and sandbox must be healthy. A tick is not an
always-on worker and does not turn Render Free into guaranteed background
compute. Long requests are bounded by the Actions job timeout; queue leases
and supervisor recovery remain responsible for interrupted work. Sustained or
latency-sensitive workloads need a dedicated worker host after the owner
approves its cost.

## Automatic contribution tracking

The background worker also schedules owner-scoped `pr_status_sync` jobs for open
contribution PRs whose last successful refresh is at least 15 minutes old. A
single active sync job is allowed per owner, and each UTC interval slot has a
stable idempotency key. The job reuses the existing GitHub status synchronizer to
refresh PR state, combined CI status, draft state, and maintainer outcome.

The scheduler performs no GitHub writes and never merges PRs. Closed and merged
PRs stop being scheduled because only locally open PR records are eligible.
Tracking runs through the same durable PostgreSQL queue and the same worker
entrypoints as discovery. The refresh interval is currently a bounded
implementation default (15 minutes), not a user preference.
