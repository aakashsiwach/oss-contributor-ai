# Live MCP, Executor, Recovery and Security Pilot

This runbook coordinates the six P0/P1 acceptance areas. It is an operator procedure;
it does not claim that production OAuth, executor, sandbox, GitHub authorization,
backup or rollback operations have already been performed.

## Safety and prerequisites

- Use a non-production workspace, a dedicated approved GitHub account and a disposable
  test repository for write-path exercises.
- Never paste OAuth access/refresh tokens, GitHub tokens, database URLs or runner
  credentials into ChatGPT messages, issues, pull requests, screenshots or CI logs.
- Store tokens in a local secret manager or process environment. Do not enable shell
  tracing (set -x).
- Keep the GitHub write gateway, digest-bound approval, review-before-submit policy
  and no-auto-merge invariant enabled.
- Do not run destructive backup/restore or rollback steps against production without
  a change/incident approval and an explicit maintenance window.

## P0 — ChatGPT MCP OAuth

The API already implements RFC 8414 authorization-server discovery, RFC 9728
protected-resource discovery, RFC 7591 dynamic client registration, authorization
code + PKCE S256, explicit consent, one-time authorization codes, access/refresh
tokens, refresh rotation and replay rejection. The automated end-to-end regression
is services/api/tests/test_mcp_oauth.py::test_oauth_dynamic_registration_authorize_consent_exchange_and_refresh.

1. Deploy the reviewed API commit to the authorized staging environment.
2. Verify GET /.well-known/oauth-protected-resource/mcp and
   GET /.well-known/oauth-authorization-server.
3. Verify POST /oauth/register accepts a public client with the exact ChatGPT redirect URI.
4. In ChatGPT, add the remote MCP server using the deployed public MCP URL and complete
   the browser consent screen. Confirm the redirect returns to ChatGPT and the
   connection reports successful authorization.
5. Revoke the test client/token after the pilot. Do not export or log its credentials.
6. Record environment, deployment SHA, UTC timestamp and pass/fail evidence only.

The user-interactive consent and ChatGPT callback cannot be completed by a repository
CI job. It requires a signed-in ChatGPT session and owner-operated staging deployment.

## P0 — authenticated MCP tool discovery and scope enforcement

Run after completing OAuth and obtaining a short-lived token in the secret manager:

    MCP_ACCESS_TOKEN="$MCP_ACCESS_TOKEN" python scripts/verify_live_mcp.py --verify-mcp

The probe checks the authenticated Streamable HTTP initialize and tools/list exchange
and verifies expected repository-write-status and executor-handoff tools.
The regression test_mcp_executor_write_scope_is_enforced_over_streamable_http proves
a read-only token cannot invoke request_external_executor_fallback. Also verify expired
and revoked tokens return HTTP 401 and record discovered tool names and scopes, not
token values.

## P0 — controlled OSS ↔ external MCP executor pilot

1. Use one owner-owned test task in a disposable public test repository.
2. Ensure the OSS Develop/Test stage has failed and the owner explicitly requests
   external fallback. Do not fabricate a failure on a production task.
3. Issue a dedicated MCP token with only tasks:read, repository:read,
   workflow:control and executor:write required for the chosen operations.
4. Request the handoff; capture its task, pinned base SHA, allowed paths, policy
   version, handoff ID and expiry.
5. Claim from exactly one executor. Verify a second token cannot claim while the lease
   is active. Allow expiry and verify only the bounded recovery claim can proceed.
6. Submit a small unified diff. Confirm server-side path/protected-file/size/secret
   checks, then confirm the existing isolated Test stage validates it.
7. Confirm patch digest and evidence are persisted, review approval is still required,
   GitHub writes go only through the audited gateway, and no PR is auto-merged.
8. Revoke the pilot token and preserve redacted evidence.

Do not hand an external MCP client GitHub credentials, provider keys, arbitrary shell
access or sandbox secrets.

## P1 — sandbox and worker recovery

Automated coverage includes single-writer job claims, expired worker-lease reclamation,
attempt-limit dead-lettering, cancelled-job non-reclaim, stale executor-handoff
reclamation, bounded claims, cancellation and sandbox cleanup/egress policies.

For a live pilot, use a disposable staging task and isolated sandbox:
1. Record task/workflow/job IDs, deployment SHA, sandbox ID and current lease expiry.
2. Terminate only the dedicated staging worker during a running test task.
3. Verify the old worker cannot renew the expired lease and a replacement worker
   reclaims only within configured retry bounds.
4. Restart/stop the disposable sandbox and verify cleanup is confirmed.
5. Verify one task/one active writer, no duplicate branch/commit/PR, and no leaked
   workspace or credentials. Preserve worker/job audit events.

## P1 — production security verification

Use the dedicated GitHub OAuth token in a secret manager:

    GITHUB_OAUTH_VERIFY_TOKEN="$GITHUB_OAUTH_VERIFY_TOKEN" python scripts/verify_live_mcp.py --verify-github-scope

The probe checks GET https://api.github.com/user and requires the OAuth X-OAuth-Scopes
header to include public_repo or repo. Also verify the account identity matches the
intended owner. Run read-only tests with a read-only token and prove each write boundary
denies access without its required scope and approval. Review secret-redaction output,
sandbox deny-by-default egress, metadata-IP blocking, and production logs for credential
leakage. Do not broaden scopes just to make a test pass; request the minimum scope
required by the selected write operation.

## P1 — backup, restore and rollback

Follow docs/runbooks/backup-restore-release-rollback.md. Use an isolated restore target
first. Record an actual provider backup/PITR identifier, restore validation, release
SHA, deployment IDs, rollback IDs, measured RPO and RTO, operator and approved change
reference. A pg_restore --list check, CI test or runbook walkthrough alone is not a
completed restore drill.

## Evidence ledger

Record each item in the live acceptance ledger with UTC timestamps and links to
redacted evidence. Keep statuses as NOT RUN, BLOCKED, PASS or FAIL. A passing unit
test is implementation evidence, not a live production pass.
