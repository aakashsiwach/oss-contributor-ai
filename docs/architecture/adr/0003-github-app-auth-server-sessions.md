# ADR-0003: GitHub App user auth with server-side sessions

- **Status:** Proposed (design: `services/api/docs/AUTH_ASSESSMENT.md`; contract `C-AUTH-1`)
- **Date:** 2026-12-02

## Context
Stage 1 requires users to connect GitHub with least privilege. Today the API has no identity, so saved data is shared and writable by anyone (threat T1).

## Decision
- A **GitHub App**, using the web application flow (authorization code) with `state` and PKCE S256, handled entirely by the backend as a confidential client.
- Stage 1 requests **no repository permissions**; it is used for identity only.
- Access and refresh tokens are encrypted at rest, keyed by `TOKEN_ENCRYPTION_KEY`, and never sent to the browser, logs, prompts or sandboxes.
- **Server-side sessions:** an opaque 256-bit cookie value, stored only as a SHA-256 hash, with absolute expiry and revocable.
- **CSRF protection:** an Origin allowlist plus a required custom header on state-changing requests.
- Opportunity data becomes per-user, behind an `AUTH_REQUIRED` rollout flag.
- **Cross-site deployment:** the frontend is on `vercel.app` and the API on `onrender.com`. The preferred fix is to proxy `/api/*` through the frontend's domain so the cookie is first-party.

## Alternatives
- OAuth App: coarse scopes, non-expiring tokens.
- JWT in browser storage: XSS-exfiltratable and hard to revoke.
- A third-party auth service: another vendor for a single provider.

## Consequences
Requires GitHub App registration (owner action), new tables (`users`, `github_credentials`, `sessions`) and an ownership migration for `saved_opportunities`. Stage 7 cross-repository PR creation may need a separate, explicitly consented grant; a spike is required before Stage 7.
