# Runbook: Incident Response

## Scope
Covers API unavailability, suspected credential exposure, abusive traffic, or unapproved GitHub write alerts.

## Triage commands (non-destructive)
1. Check API liveness & readiness:
   - `GET /health`
   - `GET /ready`
2. Inspect structured logs on Render for `X-Request-ID`, status `500`/`502`/`503`, and rate-limit spikes (`429`).
3. Verify database quota & open workspaces via `GET /api/v1/sandbox/quota` and `GET /api/v1/sandbox/workspaces`.

## Containment actions
- **Suspected `GITHUB_TOKEN`, `GITHUB_CLIENT_SECRET`, or `TOKEN_ENCRYPTION_KEY` leak:**
  1. Immediately revoke/rotate affected GitHub App credentials in GitHub Developer Settings.
  2. For `TOKEN_ENCRYPTION_KEY`, append a **new** primary Fernet key comma-separated (`<NEW_KEY>,<OLD_KEY>`) in Render env vars (`MultiFernet` decrypts existing sessions while encrypting new ones), then remove `<OLD_KEY>` after session expiry/re-login.
- **Suspected `SANDBOX_RUNNER_TOKEN` compromise or runaway sandbox spend:**
  1. Unset or rotate `SANDBOX_RUNNER_TOKEN` on Vercel AND Render simultaneously (or temporarily clear `SANDBOX_RUNNER_URL` on Render to fail closed with `503`).
  2. Call `POST /vercel-sandbox/sandboxes/<name>/stop` on any orphaned microVM or terminate in Vercel Dashboard -> Sandbox.
- **API abuse / flooding (Threat T6):**
  1. Confirm `RATE_LIMIT_ENABLED=true`.
  2. Tighten `RATE_LIMIT_READ_PER_MIN`, `RATE_LIMIT_WRITE_PER_MIN`, or `RATE_LIMIT_HEAVY_PER_MIN` temporarily without code deploy.

## Post-incident
- Record root cause, affected request IDs, and remediation in `docs/agent-coordination.md` and open a post-mortem PR if code changes are needed.
