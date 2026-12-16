# Acceptance Criteria Verification

> **Current verification refresh — 15 December 2026:** The detailed baseline below is a historical snapshot from 3 December 2026. Its statement that main CI is red because of migration 0013 is no longer current. On main commit `2b2af06d039900baf865af944e4618a3b2f72d13`, GitHub Actions run [#2268](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49585802315) completed successfully: API tests (SQLite and PostgreSQL 16), web typecheck/unit/lint/build/dependency gate, and full-stack Chromium E2E all passed. The subsequent commit adds explicit expired-worker-lease recovery tests; run [#2269](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49587333642) was queued when this refresh was prepared, so those new tests are not yet marked verified. Passing CI does not establish live Vercel microVM execution, live production OAuth, a Neon backup/restore drill, deployed worker recovery, or 5–10 independently reviewed upstream contributions. Those remain separate owner-approved acceptance gates.


**Baseline:** `main` at `970a9876787ddb5d5b71046b5bed949591baa1a4`  
**Verification date:** 3 December 2026  
**Scope:** Source and CI evidence for the ten product acceptance criteria. This report distinguishes code presence, automated verification, live deployment verification, and external acceptance evidence.

## Result

The merged implementation contains the main product path for criteria 1–8. It is not accurate to mark all ten complete yet: the current main-branch CI is red because migration `0013` adds a CHECK constraint with SQLite-incompatible `ALTER TABLE`; criteria 9 and 10 also require successful end-to-end execution and real upstream contribution evidence. This PR fixes the SQLite migration using Alembic batch mode and records the evidence boundary.

| # | Acceptance criterion | Source evidence on main | Verification / remaining proof | Status |
|---|---|---|---|---|
| 1 | Exactly two required setup activities | `apps/web/app/components/setup-checklist.tsx`; provider validation and Coding-profile test-run APIs | Verify the UI exposes only GitHub authorization and AI provider + agent profile configuration as required setup. Existing setup E2E fixture exercises both. | Implemented; automated path present |
| 2 | One-click start of the complete eight-stage workflow | `services/api/app/workflow_orchestrator.py`, `contribution_workflow_runner.py`; task workspace start/progress controls | `test_contribution_workflow_runner.py::test_worker_runner_executes_all_eight_stages_and_never_merges` exercises all eight stages in order. | Implemented; unit/integration path present |
| 3 | Single-agent execution fully integrated | Coding profile selection in worker runner and `coding_agent.py`; configured provider/model/profile settings | PR #35 adds E2E setup using the configured Coding profile. Confirm the full E2E job after migration repair. Specialist multi-agent orchestration is not required for this single-agent criterion. | Implemented; E2E rerun required |
| 4 | Reliable sandbox execution and validation | `sandbox_provider.py`, `sandbox_manager.py`, `validation_engine.py`, Vercel Sandbox adapter and contract tests | Adapter and provider contract tests exist. Real Vercel microVM execution still requires owner credentials and a deployed smoke test. | Implemented in code; live sandbox verification owner-dependent |
| 5 | Automatic PR submission according to selected policy, never automatic merge | `autonomy_policy` on Coding profile; workflow runner applies autonomous submission or review-before-submit; GitHub write gateway | Eight-stage runner asserts `auto_merge == false` and records selected policy. PR creation remains draft; no merge endpoint is called by workflow. | Implemented in code; end-to-end run required |
| 6 | Exactly one PR per contribution task, including failure recovery | `github_pr_service.py`, unique `pull_requests.task_id`, `ContributionSubmissionAttempt`, leased claim and remote PR reconciliation | `test_submission_attempts.py` verifies active claim exclusion, expired lease reclamation and retry after failure. The current main CI run passes SQLite and PostgreSQL 16. PostgreSQL concurrency/failure-injection proof remains required. | Implemented; automated suites pass on current main; production failure-injection proof remains |
| 7 | Durable pause, resume, cancellation and retry | `workflow_orchestrator.py`, `worker.py`, durable workflow/stage tables and control routes | `test_workflow_orchestrator.py` covers idempotent start, checkpoints, pause/resume, retry, cancellation and expired worker lease. CI rerun required. | Implemented; verification blocked by migration failure |
| 8 | Complete PR/CI/reviewer tracking | `github_pr_service.py::sync_pull_request_status`, worker status sync, contribution routes and UI | Existing tests cover lifecycle/status sync. Confirm live GitHub webhook/polling and reviewer-comment ingestion in deployed integration. | Implemented baseline; live integration proof pending |
| 9 | All automated tests and production-like E2E passing | `.github/workflows/ci.yml`, API and web test suites, `e2e/run-e2e.mjs` | Current main run [#49730738991](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49730738991) passed web, API SQLite/PostgreSQL 16 and full-stack Chromium E2E; queue-drain run [#49735716370](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/49735716370) also passed. | Automated CI verified on current main; live production acceptance remains |
| 10 | Five to ten genuine, independently reviewable upstream PRs | No evidence report or accepted upstream PR set found in repository | This is external acceptance evidence, not a code feature. Do not count PRs in this product repository. Run the product against real upstream repositories, submit 5–10 scoped PRs, and record each upstream repository, issue, PR URL, commit, CI status and review outcome. | Not complete; live owner-run acceptance required |

## Current CI evidence (16 December 2026)

The latest main workflow run was:

- Run: [#47065160587](https://github.com/aakashsiwach/oss-contributor-ai/actions/runs/47065160587)
- Web: passed (typecheck, unit/adapter tests, lint, production build, advisory audit)
- API: failed in SQLite migration setup; PostgreSQL and E2E jobs were skipped
- Failure: Alembic attempted to add/drop the CHECK constraint on `user_agent_profiles` using SQLite `ALTER TABLE`, which SQLite does not support.
- Change: migration `20261203_0013_agent_submission_policy.py` now uses `op.batch_alter_table` for the CHECK constraint create/drop. This is SQLite-compatible and retains native migration behavior for supported databases.

## Definition of done

Do not mark the project 100% complete until:
1. This PR's CI passes on SQLite and PostgreSQL, including all API tests.
2. Browser E2E passes against the production-like stack.
3. A controlled live smoke test verifies GitHub OAuth/write scope, configured model provider, sandbox execution, policy-controlled PR submission, no auto-merge, and PR status synchronization.
4. Failure-injection and concurrent PostgreSQL tests prove one PR per task across remote-write partial failures.
5. The evidence ledger contains 5–10 genuine upstream PRs with independent maintainer review.

The product code for criteria 1–8 is substantially present; passing automated and live acceptance evidence is still a separate requirement.
