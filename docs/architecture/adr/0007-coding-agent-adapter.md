# ADR-0007: Coding-Agent Adapter & Single-Agent Initial Selection (Stage 4.4)

- **Status:** Accepted (Architecture Baseline for Stage 4 Coding Agents)
- **Date:** 2026-12-02

## Context

Stage 4 requires a provider-neutral `CodingAgent` interface (`start_task`, `get_status`, `stream_events`, `cancel`, `collect_result`) so OSS Contributor AI can execute bounded single-issue tasks inside disposable Stage 5 sandboxes without vendor lock-in or host privilege exposure. We compared two leading open-source repository coding agents against our 8 operational criteria: **OpenHands** and **mini-SWE-agent**.

## Evaluation Matrix

| Criterion | mini-SWE-agent | OpenHands |
|---|---|---|
| **Repository-level task success** | High on focused single-issue bugfixes (~65%+ SWE-bench Verified family) with minimal prompt scaffolding | Very high on multi-file & interactive workflows when paired with full Agent Server tooling |
| **Patch quality** | Produces compact unified `git diff` directly against pinned HEAD without editor state noise | Strong multi-file refactors, but heavier agent action loop can introduce broader diff churn unless tightly path-guarded |
| **Test success** | Linear bash-loop runs repo test commands deterministically and reports exit codes cleanly | Richer browser/IDE/IPython runtimes; requires stricter tool gating to keep tests deterministic |
| **Tool permissions** | Narrow, explicit command execution + patch/diff capture; trivial to run read-only GitHub-free containers | Full runtime plugin suite (browser, Jupyter, MCP, editor) expands attack surface requiring `DefenseClaw`/policy filtering |
| **Sandbox compatibility** | Pure Python CLI process; runs inside a single constrained non-root container/microVM with no Docker socket | Standard deployment uses a multi-container Runtime/Agent Server often expecting nested Docker control unless configured with external runtime API |
| **Resource consumption** | Minimal (<150 MB container overhead beyond target repo toolchain) | Heavy (~1.5–3 GB+ container/runtime footprint + persistent Event Stream server) |
| **Execution time** | Fast cold start (<2s) for short bounded repair tasks | Slower startup and runtime provisioning overhead per task |
| **Operational complexity** | Low: single stateless worker invocation, straightforward wall-clock & token accounting | High: stateful Agent Server WebSocket/REST session orchestration and event stream persistence |

## Decision

1. Implement the provider-neutral `CodingAgent` Protocol across **both** adapters behind one registry (`mini-swe-agent` and `openhands` HTTP Agent Server adapter), **starting with `mini-SWE-agent` as the sole default production runner** for bounded single-issue tasks.
2. Keep `OpenHands` behind explicit configuration (`CODING_AGENT_DEFAULT=openhands` + `OPENHANDS_RUNTIME_URL`) rather than running multiple agents simultaneously in production, adding multi-agent routing only when empirical Stage 8 benchmarks demonstrate task classes that outperform `mini-SWE-agent`.
3. Enforce server-side policy controls (`allowed_paths`, `DEFAULT_PROTECTED_PATHS`, token/time/retry budgets, zero host secrets, zero GitHub write tokens) regardless of which adapter runs.

## Consequences

- Clean Stage 4 → Stage 5 integration: `mini-SWE-agent` invocations map 1-to-1 to disposable sandbox workspaces (`ADR-0006`) without requiring Render or worker hosts to run Docker-in-Docker Agent Servers.
- Future adapter additions or benchmark-driven upgrades swap cleanly without touching persistence, task lifecycle, Stage 6 approval, or Stage 7 PR workflows.
