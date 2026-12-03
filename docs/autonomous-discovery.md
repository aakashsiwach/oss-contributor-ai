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

To make discovery recurring and automatically feed the contribution orchestrator, the next implementation slice must add durable scan scheduling, per-user quotas, candidate/task deduplication, and a safe context-to-task handoff. It must reuse the existing PostgreSQL job queue and workflow state machine rather than creating a second scheduler.
