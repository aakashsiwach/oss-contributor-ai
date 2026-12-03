# ADR-0009: Setup-Time Autonomy Policy for Contribution Submission

- **Status:** Accepted — requires owner acceptance before implementation.
- **Date:** 2026-12-03
- **Related:** Product specification §2, §6; ADR-0003; ADR-0007; ADR-0008.

## Context

The product requirement is that users complete only two required setup activities: GitHub authentication/authorization and AI agent/provider configuration. After setup, the eight-stage contribution lifecycle should run without mandatory manual intervention at every stage.

The current implementation has a stricter gate: `services/api/app/github_pr_service.py` requires an explicit `TaskApproval(decision='approved')` bound to the exact patch digest before every GitHub write, and the task lifecycle includes `awaiting_review` and `approved` states. This is safe, but it makes per-task human approval mandatory and therefore does not yet meet the agreed two-setup product experience.

## Decision proposed

Move the contribution autonomy choice into the second setup activity (AI agent configuration). Support two explicit policy modes:

1. **Review before submit:** the system completes discovery through validation and waits for optional human review before branch/PR creation.
2. **Autonomous PR submission:** the system may create a branch and draft pull request automatically after all policy checks pass, using the user's explicitly granted GitHub write permissions.

The user selects the mode during setup. Do not add a mandatory approval interaction to every contribution. The product may offer pause/review controls at any time.

## Mandatory server-side safeguards in both modes

- GitHub authorization must include the required least-privilege write permissions for the selected mode; missing or revoked scopes fail closed.
- Submission authorization is bound to the user, repository, task, pinned base commit, exact patch digest, target branch, and policy version.
- The final patch is independently validated; required tests and security checks must pass.
- Reject protected/out-of-scope file changes, duplicate PRs, stale/closed issues, unsafe diffs, and policy violations.
- Record an immutable audit event identifying whether authorization came from explicit human review or the setup-time autonomy policy.
- Re-check policy, permissions, patch digest, repository state, and idempotency immediately before each external GitHub write.
- Never auto-merge. Only repository maintainers decide whether to merge.
- If policy state, authorization, or validation evidence is uncertain, fail closed and explain the blocker.

## Implementation implications

- Extend the existing approval/policy model to represent authorization source and policy version; avoid bypassing the current patch-digest binding.
- Update task state transitions so autonomous mode can move from successful validation to authorized submission without a mandatory `awaiting_review` interaction.
- Keep review-before-submit behavior available.
- Update API schemas, UI setup, audit events, tests, and migration strategy together.
- Preserve the existing single GitHub write gateway; do not scatter GitHub write calls into agents or workers.
- Do not implement until this ADR is accepted and the exact permission scopes and default mode are agreed.

## Consequences

This aligns the user experience with the two-setup requirement while retaining server-side authorization, evidence checks, auditability, and maintainer control. It increases the importance of policy versioning, scope verification, and testing the autonomous submission path.
