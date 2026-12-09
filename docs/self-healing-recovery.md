# Self-healing contribution workflow: recovery and rollback contract

## Failure classes

The workflow supervisor handles lost workers, expired/missing queue leases, dead-lettered
jobs, database interruptions, and transient runner/provider failures. It uses a separate,
bounded workflow retry counter with backoff. Coding attempts are charged only when an
actual coding execution begins; model timeouts and provider transport failures do not
consume that budget. Invalid model output, exhausted user budgets, patch-scope violations,
secret findings, and other policy failures remain fail-closed and require intervention.

## Recovery decision

1. Re-read the workflow and task under database row locks.
2. Reconcile the durable coding checkpoint before starting a new model request.
3. If a patch and its digest are persisted and match the pinned commit/scope, resume
   sandbox verification from that patch instead of asking the model to regenerate it.
4. If no complete patch exists, retry only within the workflow retry budget and backoff.
5. If a stage already produced a durable output (for example, a PR record), reconcile
   that output before repeating the external operation.
6. Never resume paused/cancelled workflows or bypass approval gates.

## Rollback boundary

Coding changes are prepared and checked in an isolated sandbox rooted at the task's pinned
base commit. The coding agent must not write to the user's repository branch. The sandbox
is destroyed after validation, and cleanup must be verified. If sandbox creation,
patch application, or validation fails, discard that isolated workspace and recreate it
from the same pinned commit; retain only a digest-verified durable patch checkpoint.
A patch that fails digest, allowed-path, protected-path, secret, or policy checks is
rejected, not automatically retried with relaxed rules.

GitHub writes happen only in the policy-aware PR submission stage. Before retrying that
stage, reconcile the persisted PR record and matching approval/digest. Never auto-merge,
force-push, reset, or rewrite a user's branch as part of recovery. If submission outcome
is ambiguous and no matching persisted PR can be found, stop for reconciliation rather
than issuing a potentially duplicate write.

## Operator signals

Use workflow correlation ID, stage-run ID, queue job ID, coding run ID, pinned commit SHA,
and patch SHA-256 together when diagnosing an incident. A terminal retry-budget failure
is intentionally visible; an operator retry should preserve a verified checkpoint whenever
possible instead of clearing it and paying for another model execution.
