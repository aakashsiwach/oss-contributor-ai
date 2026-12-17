# Production-readiness implementation handoff

**Updated:** 2026-12-16  
**Purpose:** Keep implementation, CI evidence, external service state and owner-only actions distinct.

## Current known baseline

Main is at `0c0cf64c227b8380cc58620c0d57c5ff50fcf882` (PR #127), after the fail-closed autonomy-policy/test/documentation updates at `44c1bebd04bd9b3a67dbbb93531f693b6e371d5c`. PR #127 adds the responsive collapsible workspace sidebar and an incremental API core package layout with compatibility imports. Current main CI run [#49971607697](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49971607697) was observed with web passed and API SQLite tests running; PostgreSQL and E2E were not yet verified. The previous format failure on `44c1beb` is superseded by the formatting correction in PR #127, but the current run must finish before claiming a green main CI baseline.

The repository README and existing production-readiness ledger describe an extensive implementation and test suite. They also explicitly state that live microVM execution, production credential verification, deployed worker/database recovery and genuine upstream contribution acceptance are not yet proven. The 8 December ledger update is historical; it must not be silently presented as a fresh live infrastructure inspection.

## Required gates before a production-readiness claim

| Gate | Required evidence | Safe automation boundary |
|---|---|---|
| Main-branch correctness | Current main SHA, CI run URL, all required jobs green | Read-only CI inspection is safe |
| Production configuration | Required key names present; values never read or logged | Owner configures secrets |
| API deployment | Current deployed commit matches approved main SHA; readiness probe and authenticated smoke tests | Owner approves deployment |
| Database durability | Non-destructive backup/restore or recovery-branch drill with evidence | Owner approves any database mutation |
| Sandbox isolation | Live disposable microVM create/execute/poll/cleanup; network and credential isolation evidence | Owner provisions credentials and approves live execution |
| Worker recovery | Restart/retry/lease-expiry test against deployed worker and persistent queue | No production job mutation without approval |
| Security review | Threat model, dependency audit, auth/tenant isolation, audit-log and secret-redaction review | No secret disclosure |
| Real upstream outcome | 5–10 genuine contribution attempts with maintainer/CI outcomes | Each external contribution remains human-approved |

## Implementation order

1. Refresh the main-branch CI and pull-request state before changing deployment code.
2. Reconcile this document and [production-readiness.md](production-readiness.md) with newly observed evidence; preserve historical snapshots.
3. Add or repair deterministic tests for sandbox lifecycle, worker restart/lease recovery, auth/tenant isolation and secret redaction.
4. Keep production sandbox execution fail-closed until live credentials and isolation are verified.
5. Run the documented recovery drill on a disposable recovery branch, never by resuming or mutating a production database without approval.
6. Complete the upstream contribution acceptance exercise with human review for every repository and patch.

## Explicitly not claimed

- No production-readiness certification.
- No live microVM execution claim without a fresh successful smoke-test record.
- No backup/restore claim without a dated recovery-drill artifact.
- No production secret verification by reading secret values.
- No automated merge or unattended external contribution submission.
- No paid plan upgrade, paid cloud resource creation, or paid model invocation without explicit owner approval.

## Evidence record template

For each gate, record: date/time (UTC), repository commit SHA, environment identifier (never credentials), command/workflow URL, result, relevant artifact URL, operator/approver, limitations and follow-up issue. Redact tokens, connection strings, private user data and sandbox payloads.
