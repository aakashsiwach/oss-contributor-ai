# GitHub Connected App

The authenticated connector is exposed under `/api/v1/github/connected`. It uses the existing GitHub authorization-code + PKCE login and server-side session. The browser never receives the GitHub access or refresh token.

## Configuration

Set these values on the API service (Render or local environment):

- `GITHUB_CLIENT_ID`
- `GITHUB_CLIENT_SECRET`
- `GITHUB_OAUTH_REDIRECT_URI=https://<api-host>/api/v1/auth/github/callback`
- `FRONTEND_URL=https://<web-host>`
- `TOKEN_ENCRYPTION_KEY=<Fernet key>`
- `AUTH_REQUIRED=true` for production user-scoped data
- `CORS_ORIGINS=https://<web-host>`

Generate a Fernet key with:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

The GitHub OAuth App callback URL must exactly match `GITHUB_OAUTH_REDIRECT_URI`. For private repository access, configure the GitHub App/OAuth application with the required repository permissions and request only the minimum access required by the product. GitHub enforces the actual permissions per repository; the API reports permission failures rather than bypassing them.

## API

All routes below require a valid application session created by `/api/v1/auth/github/login`.

| Method | Route | Purpose |
|---|---|---|
| GET | `/account` | Connected account and granted scopes |
| GET | `/repositories` | Accessible repositories; visibility, affiliation, sort and pagination |
| GET | `/repositories/{owner}/{repo}` | Repository metadata and permissions |
| GET | `/repositories/{owner}/{repo}/contents?path=` | Root or nested directory / file content |
| GET | `/repositories/{owner}/{repo}/issues` | Repository issues |
| GET | `/repositories/{owner}/{repo}/pulls` | Pull requests |
| GET | `/repositories/{owner}/{repo}/branches` | Branches |
| GET | `/repositories/{owner}/{repo}/commits` | Commit history |
| GET | `/search/code?q=...&repository=owner/name` | Search code in accessible repositories |
| GET | `/search/issues?q=...` | Search issues and PRs in accessible repositories |
| POST | `/repositories/{owner}/{repo}/issues` | Create an issue (CSRF protected; GitHub permission required) |

Existing task approval and contribution routes remain the guarded path for creating contribution branches and draft pull requests. Do not add direct push/merge actions to agent tools without an explicit approval record.

## Security model

- Access and refresh tokens are encrypted at rest with `TOKEN_ENCRYPTION_KEY`.
- Tokens are never serialized to frontend responses, logs, prompts, or sandbox environment variables.
- API requests are made server-side and use the authenticated user's credential.
- Expiring tokens are refreshed server-side where refresh credentials are available; otherwise the user is asked to reconnect.
- GitHub remains the source of truth for repository access and write permissions.
- State-changing API requests require the existing CSRF header and an allowlisted Origin.
- Repository files, issues, and pull-request text must be treated as untrusted content by downstream AI agents.

## Frontend

After GitHub sign-in, the workspace displays the connected repositories panel. It supports filtering repositories, private/public visibility labels, repository permission indicators, and browsing the root directory. The API also exposes issues, PRs, branches, commits and file content for subsequent repository detail views.

## Production rollout

1. Configure the GitHub OAuth App callback and API environment variables.
2. Confirm the deployed API has this branch's code and database migrations are current.
3. Deploy the Next.js frontend with `NEXT_PUBLIC_API_BASE_URL` pointing at the API origin (or configure the existing same-origin API proxy).
4. Sign in and verify `GET /api/v1/github/connected/account` and `GET /api/v1/github/connected/repositories`.
5. Test public and private repository visibility with an account that has the corresponding access.
6. Verify write actions return GitHub's permission error when the app/user lacks write access.


## Portal login and owner approval

For a private portal, enable the following API environment settings:

- `AUTH_REQUIRED=true` — require a signed-in session for all application API routes.
- `REQUIRE_USER_APPROVAL=true` — new GitHub accounts remain pending until the portal owner approves them.
- `GITHUB_ADMIN_LOGINS=your-github-login` — comma-separated GitHub usernames that bootstrap as portal administrators.

The configured administrator signs in once. Their GitHub username is promoted to administrator and approved automatically. Every other account can complete GitHub OAuth, but sees an **Approval pending** screen and cannot call protected application APIs until an administrator approves it. Administrators see an Access requests panel with Approve and Reject actions. Rejected accounts remain blocked.

Migration `0008` moves existing accounts to pending as well, so no previous account bypasses the owner approval gate. Configure the owner login in `GITHUB_ADMIN_LOGINS` and sign in; that account is promoted to administrator and approved automatically. Do not leave the admin allowlist empty in a production portal.

### Same-origin deployment

For production, configure the Next.js rewrite target (`API_PROXY_TARGET`) to your API origin and use the same-origin `/api` routes from the browser so the HttpOnly session cookie is first-party. Set `FRONTEND_URL`, `GITHUB_OAUTH_REDIRECT_URI`, `CORS_ORIGINS`, and secure cookies to the deployed HTTPS origins.

### Access control behavior

- OAuth callback, auth config/session introspection, logout and health probes stay reachable so users can sign in or sign out.
- Other `/api/v1/*` routes are denied unless the session belongs to an approved user.
- Admin approval actions require an approved admin session and CSRF protection.
- Approval is portal access only; it does not grant additional GitHub repository permissions.
