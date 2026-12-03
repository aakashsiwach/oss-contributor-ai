# M3–M5 implementation slice

This branch introduces the first shared orchestration kernel for the multi-agent
contribution pipeline.

## M3 — Agent orchestration

- Fixed, reviewable dependency graph for research, issue qualification, repository
  analysis, planning, coding, testing and code review.
- Independent stages run concurrently with a configurable semaphore.
- Downstream stages receive only the outputs of their declared dependencies.
- Retry policy is injected by the provider adapter; the core retries only errors
  explicitly classified as transient.

## M4 — End-to-end workflow foundation

- A single workflow result captures ordered stage outcomes, model identifiers,
  latency, token use, cost and attempt counts.
- The orchestrator can be called by the existing task/sandbox lifecycle without
  replacing its patch validation, human review or draft-PR path.
- This kernel does not claim to autonomously edit a repository: the existing
  sandbox executor remains the only code-writing boundary.

## M5 — Safety and operational limits

- Per-agent and aggregate wall-time, token, output-size and cost ceilings.
- Role-level tool capability ceilings; profile settings can only narrow them.
- No tool execution, shell execution, network access, or GitHub write is exposed
  by this module.
- Context and model output must be bounded JSON objects.
- Cancellation propagates; stage errors fail the workflow rather than silently
  passing partial artifacts to later agents.

## Remaining integration

This is the first implementation slice, not a claim that all M3–M5 product work
is complete. The next slice must connect this kernel to authenticated task
endpoints, persist workflow/step records with migrations, expose progress and
cancellation to the UI, and exercise the sandbox-to-review path in integration
tests. Human approval remains mandatory before any GitHub write.
