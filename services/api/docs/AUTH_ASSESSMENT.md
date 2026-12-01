# GitHub Authentication: Architecture Assessment (Stage 1)

Status: **implemented and tested with GitHub mocked** (branch `feature/stage-1-github-auth`; contract in `../API_CONTRACT.md` section 5). **Not deployed:** production needs the GitHub App registration and secrets listed in [Blockers](#blockers), and the frontend proxy (option (a)) before `AUTH_REQUIRED=true` can be set.

## 1. What authentication is for

| Stage | Need | GitHub access required |
| --- | --- | --- |
| 1 | Identify the user; scope saved opportunities per user; higher search rate limit (user-to-server) | None beyond identity (public data only) |
| 7 | Fork a repository, push a branch, open a draft PR | Write access to the user's fork; PR creation on the upstream repo |

Stage 1 needs **identity only**. We should not request write permissions until Stage 7.

## 2. Recommended flow

**GitHub App, using the web application flow (authorization code) with `state` and PKCE (S256), handled entirely by the backend as a confidential client.**

Why a GitHub App rather than an OAuth App:

- Fine-grained permissions. Stage 1 can request no repository permissions at all, whereas OAuth App scopes are coarse (for example `public_repo` grants write access to every public repository the user can push to).
- User access tokens expire after 8 hours and come with refresh tokens, so a leaked token has limited value.
- GitHub recommends GitHub Apps over OAuth Apps for new integrations.

Flow:

1. The browser navigates to `GET /api/v1/auth/github/login`. The backend generates a random `state` and a PKCE `code_verifier`. It stores both server-side, or in a short-lived signed HttpOnly cookie, then redirects (302) to `https://github.com/login/oauth/authorize?client_id=…&redirect_uri=…&state=…&code_challenge=…&code_challenge_method=S256`.
2. GitHub redirects to `GET /api/v1/auth/github/callback?code=…&state=…`. The backend checks `state` in constant time and rejects mismatches or replays. It then exchanges `code` and `code_verifier` for tokens at `POST https://github.com/login/oauth/access_token` using the client secret, and calls `GET /user` to get the stable numeric GitHub user id.
3. The backend upserts the user, stores the tokens encrypted, creates a server-side session, sets the session cookie, and redirects to an **allowlisted** frontend URL. It never redirects to a URL supplied in a request (prevents open redirects).
4. `GET /api/v1/auth/me` returns the current user or `401`. `POST /api/v1/auth/logout` deletes the session and clears the cookie.

### Open question for Stage 7 (decide before then, not a Stage 1 blocker)

A GitHub App user token can only act where the app has access. Opening a PR against a third-party upstream repository where our app is not installed may not be possible with GitHub App permissions alone. An OAuth App with `public_repo` can do this, but with much broader access. **This needs a short verification spike before Stage 7.** Possible outcomes are a GitHub App for sign-in plus a separately consented OAuth grant at contribution time, or an OAuth App throughout. The Stage 1 design below works with either.

## 3. Token storage and session security

- **GitHub tokens never reach the browser**, logs, error messages, model prompts, or sandbox containers.
- **Encrypted at rest.** Access and refresh tokens are stored encrypted with an authenticated cipher (Fernet/AES-GCM via the `cryptography` package), keyed by `TOKEN_ENCRYPTION_KEY` from the environment. Storing a key id alongside each row allows key rotation. Refresh happens server-side when the access token is near expiry. If a refresh fails, the credential is deleted and the user must sign in again.
- **Server-side sessions.** The cookie holds an opaque 256-bit random id. The database stores only its SHA-256 hash, `user_id`, `expires_at`, and `last_seen_at`. Sessions have an absolute TTL and are revocable by deleting the row.
- **Cookie attributes:** `HttpOnly; Secure; SameSite=Lax; Path=/`. `Secure` may be disabled only for local `http://localhost` development, through an explicit setting.
- **CSRF.** Cookie-authenticated `POST`/`DELETE` requests also require an allowlisted `Origin` header, plus a custom header such as `X-Requested-With` that a cross-site form cannot set. `SameSite=Lax` is defense in depth.
- **CORS.** Switch to `allow_credentials=True` with the explicit `CORS_ORIGINS` list. A wildcard origin must never be combined with credentials.
- **Least data.** Store GitHub user id, login, and avatar URL only. Do not request the email scope unless a feature needs it.

## 4. Proposed backend changes (when unblocked)

- Tables: `users` (unique `github_user_id`), `github_credentials` (encrypted tokens, expiries, `user_id` FK), `sessions` (hashed id, `user_id`, `expires_at`).
- `saved_opportunities` gains `user_id` (FK). The uniqueness constraint becomes `(user_id, opportunity_type, github_id)`, so different users can save the same issue. Existing unowned rows are either assigned to the first user or deleted, to be decided at migration time.
- A dependency `get_current_user` returns `401` when unauthenticated. The opportunity endpoints filter by the current user, and another user's id returns `404` rather than `403` to avoid leaking existence.
- Discovery endpoints stay public. When a user is signed in, they can use that user's token for higher rate limits.
- New dependency: `cryptography`.

## 5. Environment variables

| Variable | Purpose | Notes |
| --- | --- | --- |
| `GITHUB_CLIENT_ID` | GitHub App client id | Already in `.env.example` |
| `GITHUB_CLIENT_SECRET` | GitHub App client secret | Already in `.env.example`; secret |
| `GITHUB_OAUTH_REDIRECT_URI` | Callback URL, must exactly match the app setting | New, e.g. `http://localhost:8000/api/v1/auth/github/callback` |
| `FRONTEND_URL` | Post-login and post-logout redirect target (allowlisted) | New, e.g. `http://localhost:3000` |
| `TOKEN_ENCRYPTION_KEY` | Key for encrypting tokens at rest | New; secret; generate with `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `SESSION_TTL_SECONDS` | Absolute session lifetime | New, optional, default 7 days |
| `SESSION_COOKIE_SECURE` | Set the `Secure` flag on cookies | New, optional, default `true`; `false` only for local http |
| `GITHUB_APP_ID`, `GITHUB_PRIVATE_KEY` | App installation tokens | Already in `.env.example`; **not needed for user sign-in**; only needed later if the app acts as itself |

## 6. Frontend integration required (`apps/web`, not owned by backend)

- A "Sign in with GitHub" control that does a **top-level navigation** (link, not `fetch`) to `${API_BASE}/api/v1/auth/github/login`.
- All API calls use `fetch(..., { credentials: "include" })`. State-changing calls send the agreed CSRF header.
- On load, call `GET /api/v1/auth/me` and show the signed-in state or the sign-in prompt. Handle `401` from opportunity endpoints by prompting sign-in.
- A sign-out button calling `POST /api/v1/auth/logout`.
- Locally, `localhost:3000` → `localhost:8000` is same-site, so `SameSite=Lax` cookies work. In production, serve the API from the same site (for example `api.example.com` with `app.example.com`) or proxy it through Next.js rewrites.

## Blockers

These need action from the project owner before implementation:

1. **Register a GitHub App** (Settings → Developer settings → GitHub Apps):
   - Callback URL: `http://localhost:8000/api/v1/auth/github/callback`. Add the production URL later.
   - Enable "Expire user authorization tokens".
   - Leave "Request user authorization (OAuth) during installation" off; we only need sign-in.
   - Webhook: inactive for now.
   - Repository permissions: none. Account permissions: none.
   - Generate a client secret.
2. Provide `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, and a generated `TOKEN_ENCRYPTION_KEY` through the local `.env` or deployment secrets. **Never commit them.**
3. Approve the root-level `.env.example` additions listed above. Root files are not owned by the backend agent.
