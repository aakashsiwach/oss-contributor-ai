# Autonomous Repository Engineering Platform

**Status:** Accepted for incremental implementation  
**Date:** 2026-12-16

## Context

The platform is evolving from an owner-scoped OSS contribution workflow into a
repository engineering control plane. It must observe repository events, investigate
failures, qualify issues, execute bounded changes in isolated sandboxes, validate
patches, and manage pull requests under explicit repository policy.

GitHub is the first provider. The domain boundary must not bind workflow state,
agent orchestration or policy evaluation to GitHub REST shapes so another provider
can be added later.

## Architecture decisions

1. **Keep the existing durable runtime.** PostgreSQL BackgroundJob leases,
   WorkflowStageRun checkpoints, the existing worker, Vercel Sandbox adapter and
   GitHub write gateway remain the execution substrate. Do not introduce a second
   queue, backend or orchestration runtime.
2. **Event-driven ingress.** Signed GitHub webhooks are validated before parsing,
   deduplicated by X-GitHub-Delivery, reduced to minimal metadata and translated into
   durable jobs. Webhook requests never execute models, shell commands or GitHub
   writes synchronously.
3. **Repository-scoped policy.** Each connected owner can independently enable
   default-branch CI repair and issue automation for repositories the connected
   GitHub identity can access. All automation is disabled by default.
4. **Issue qualification before coding.** Only opened/reopened issue events enter
   the existing discovery/qualification pipeline. Questions, duplicate-labelled
   issues and security/vulnerability disclosures are routed to manual triage.
   Issue content remains untrusted context and cannot change tool permissions.
5. **Bounded CI response.** A failed workflow_run on the configured default branch
   queues a targeted health scan only when the repository policy is enabled. The
   existing scanner redacts logs and classifies failures before any repair task.
6. **Agent capability boundaries.** Research, qualification, investigation, planning,
   coding, testing and review remain separate roles with role-level capability
   ceilings. Coding runs only in the configured isolated sandbox; agents never
   receive raw GitHub or provider credentials.
7. **Policy-gated merge.** Auto-merge is a per-repository opt-in and remains disabled
   by default. Human review remains required by default. A future merge executor
   must require the configured required checks, approval, no draft/conflict state,
   unchanged head SHA, successful security validation, and a post-merge default
   branch CI verification. No bypass of branch protection is permitted.
8. **Provider seam.** Repository identity, event, issue, check, pull request and merge
   policy are domain concepts. GitHub is the first adapter; GitLab must be added as
   a separate adapter rather than leaking provider-specific payloads into workflow
   state.

## Current implementation slice

- Added per-repository policy and minimal webhook delivery persistence.
- Added signed webhook endpoint with HMAC-SHA256 validation and delivery deduplication.
- Added policy API that verifies repository access with the connected GitHub identity.
- Routes failed default-branch workflow events to targeted CI health jobs.
- Routes opened/reopened candidate issues to the existing bounded qualification
  pipeline; sensitive/question/duplicate categories are held for manual triage.
- All webhook work is asynchronous through the existing PostgreSQL queue.

## Explicit remaining work

- GitHub App installation/account registry for multiple personal accounts and
  organizations. The current OAuth credential store is one GitHub identity per
  workspace user; webhook installation IDs are captured but not yet resolved to
  separately stored installation credentials.
- LangGraph adapter and durable graph checkpoint integration. The current bounded
  agent DAG is retained until parity and recovery tests exist.
- Automated repair task creation for classified code-caused CI failures, with
  infrastructure/flaky/dependency failures held or routed to specialist agents.
- Full dashboard for connected accounts, repository policies, event timeline,
  agent workforce, validation evidence and merge eligibility.
- Required-check/review-aware automatic merge executor and post-merge CI verification.
- End-to-end live GitHub App/webhook/sandbox tests and production restore/rollback drills.

## Safety invariants

- No automatic work on repositories without explicit owner policy.
- No automatic coding for ambiguous, duplicate, question or security disclosure issues.
- No direct pushes to protected branches.
- No secrets in webhook receipt records, job payloads, model context or logs.
- No merge unless policy explicitly enables it and all repository gates pass.
- All retries and webhook deliveries are idempotent and bounded.
