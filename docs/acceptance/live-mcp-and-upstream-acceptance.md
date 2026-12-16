# Live MCP and Upstream Contribution Acceptance

This plan defines eight independently verifiable acceptance tests. A local unit test,
mocked GitHub response, or PR in this product repository is not an upstream acceptance
result. Record live outcomes only after running against the authorized deployment and
real upstream repositories.

## Test matrix

| ID | Acceptance test | Pass evidence |
|---|---|---|
| MCP-01 | OAuth protected-resource and authorization-server discovery | Live metadata URLs point to the configured issuer/resource; PKCE S256 is advertised |
| MCP-02 | ChatGPT OAuth handshake | Dynamic client registration, signed-in consent, state round-trip, authorization-code exchange and refresh-token rotation succeed |
| MCP-03 | Authenticated MCP discovery | MCP initialize and tools/list succeed using the ChatGPT-issued bearer token; expected read/write tools and input schemas are present |
| MCP-04 | Scope enforcement | Read-only token can list/read tools but cannot call workflow, executor or GitHub write tools; revoked/expired token is rejected |
| MCP-05 | OSS-to-GitHub executor pilot | A single opted-in task is handed off to one MCP executor lease; a competing token cannot claim/write; returned patch is independently sandbox-validated |
| MCP-06 | Sandbox/worker recovery | Kill/restart a worker during a disposable sandbox run; stale lease/workspace is reconciled, cleanup is verified, and no duplicate PR is created |
| MCP-07 | Production authorization/security | GitHub /user identity and OAuth scope header prove public_repo or repo; least-privilege behavior, secret redaction, path/egress policy and no-auto-merge are verified |
| UP-01 | Genuine upstream contribution acceptance | Five to ten distinct, scoped upstream PRs satisfy the evidence requirements below and receive independent maintainer review |

## Live execution

The repository contains two read-only live probes:

- scripts/verify_live_deployment.py checks frontend/API readiness and can perform a
  disposable sandbox lifecycle smoke test when explicitly enabled.
- scripts/verify_live_mcp.py checks OAuth metadata and the unauthenticated Bearer
  challenge. With MCP_ACCESS_TOKEN it performs MCP initialize and tools/list. With
  GITHUB_OAUTH_VERIFY_TOKEN it checks the live GitHub identity and OAuth scopes.

Example:

    python scripts/verify_live_mcp.py
    MCP_ACCESS_TOKEN=... python scripts/verify_live_mcp.py --verify-mcp
    GITHUB_OAUTH_VERIFY_TOKEN=... python scripts/verify_live_mcp.py --verify-github-scope

Do not place token values in shell history, CI logs, screenshots or this evidence file.
The probes never create a GitHub branch, commit, issue, comment or pull request.

## Upstream PR evidence requirements

Count only 5–10 distinct pull requests in repositories outside this product repository.
For every PR record:

1. upstream owner/repository, actionable issue URL and qualification rationale;
2. pinned base commit SHA and duplicate/conflicting-PR check;
3. task/workflow correlation ID, allowed paths and policy version;
4. patch SHA-256 and changed-file list;
5. sandbox identity, test commands, exit codes and cleanup verification;
6. independent review result and maintainer identity/role (public GitHub URL);
7. PR URL, creation timestamp, CI conclusion and current state;
8. whether the maintainer requested changes, approved, closed or merged the PR.

Never create empty, duplicate, speculative or deliberately low-quality PRs to reach the
count. Do not submit where contribution rules prohibit automation. Never auto-merge.
A successful PR creation is not acceptance: record independent maintainer review and
CI evidence. Stop if the quality gate fails.

## Status ledger

| ID | Status | Evidence URL / correlation ID | Notes |
|---|---|---|---|
| MCP-01 | Not run | | |
| MCP-02 | Blocked on live ChatGPT authorization | | |
| MCP-03 | Blocked on live OAuth token | | |
| MCP-04 | Not run | | |
| MCP-05 | Blocked on GitHub write scope and configured coding provider | | |
| MCP-06 | Not run against deployed worker/sandbox | | |
| MCP-07 | Blocked on GitHub public_repo/repo authorization | | |
| UP-01 | Not run; no upstream PRs fabricated | | |

Update this table only with captured evidence. CI success does not change the live
acceptance status.


## 16 December 2026 — implementation follow-up

- The API OAuth implementation already has an end-to-end regression for dynamic client
  registration, signed-in consent, authorization-code exchange, PKCE validation,
  refresh-token rotation and refresh-token replay rejection. See
  `services/api/tests/test_mcp_oauth.py`.
- Added a Streamable HTTP regression that creates a read-only MCP token, initializes
  the real mounted MCP transport, and attempts the executor fallback tool. The call
  must fail with the missing `executor:write` scope before task lookup or mutation.
  See `services/api/tests/test_mcp_server.py`.
- The live ChatGPT browser consent/callback, deployed MCP discovery, external executor
  pilot, worker-kill/sandbox-restart drill, production GitHub scope check and actual
  database restore/deployment rollback remain operator-run acceptance tests. See
  `docs/runbooks/live-mcp-executor-security-acceptance.md`.
- Do not promote any of those live statuses based solely on the new automated test.
