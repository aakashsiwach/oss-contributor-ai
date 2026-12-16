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

## OAuth scope model

Initial sign-in requests `read:user` so the platform can identify the account without granting repository write access. Public repository discovery and read-only tracking remain available in this state.

When the user chooses an action that needs to create a fork, branch, commit, or pull request, the frontend starts `/api/v1/auth/github/login?write_access=true`. That authorization request adds the least-privilege `public_repo` scope. The callback stores the actual granted scopes, and the API checks them again at each GitHub write boundary. A successful sign-in alone never implies write authorization.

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
| GET | `/api/v1/insights/owned-repositories/ci-health/scan` | Refresh recent GitHub Actions status for up to 100 personally owned repositories |
| GET | `/repositories/{owner}/{repo}/commits` | Commit history |
| GET | `/search/code?q=...&repository=owner/name` | Search code in accessible repositories |
| GET | `/search/issues?q=...` | Search issues and PRs in accessible repositories |
| POST | `/repositories/{owner}/{repo}/issues` | Create an issue (CSRF protected; GitHub permission required) |

Existing task approval and contribution routes remain the guarded path for creating contribution branches and draft pull requests. Do not add direct push/merge actions to agent tools without an explicit approval record.

### Owned-repository CI health scan

The authenticated Engineering Intelligence workspace exposes `GET /api/v1/insights/owned-repositories/ci-health/scan`. It resolves the connected GitHub login, enumerates only repositories whose owner login matches that account, and checks the latest five Actions runs on each repository's default branch (maximum 100 repositories per request, four concurrent run-list requests). GitHub App user tokens are enumerated through the user's installations and filtered by repository owner; OAuth tokens use `/user/repos?affiliation=owner` and are filtered again against the authenticated login. Organization and collaborator repositories are excluded even when an installation grants access.

The response reports per-repository state (`healthy`, `failing`, `in_progress`, `no_workflows`, or `unavailable`), latest run metadata, counts, and whether the 100-repository cap was reached. Recent run snapshots are upserted into the existing owner-scoped `github_build_runs` table, so the existing build history, job/step and bounded-log views can be used for drill-down. The scan is user-triggered; it does not create a new background schedule, change GitHub state, fix code, or merge PRs. A GitHub rate-limit response is surfaced by the API and should be retried after the supplied `Retry-After` value.

### `GET /repositories` and GitHub App installations

The sign-in credential is a **GitHub App user-to-server token** (`ghu_…`, 8-hour expiry with a refresh token). GitHub returns only repositories where the App is **installed** for these tokens, whatever the user's own access is. The endpoint therefore:

- For `ghu_` tokens, lists `GET /user/installations`, then aggregates `GET /user/installations/{id}/repositories` (de-duplicated, capped at 1,000 repositories). It applies `visibility`, `sort` and `page`/`per_page` server-side. When `affiliation=owner`, it also resolves the authenticated GitHub identity and filters repositories by the repository owner's login (case-insensitive); installation scope alone can include organization and collaborator repositories and is not proof of personal ownership. Other affiliation values retain the installation-visible result because GitHub App installation responses do not expose OAuth's full affiliation semantics.
- For OAuth App tokens (`gho_…`), keeps the original `GET /user/repos` listing.

Additive response fields (older clients can ignore them):

```json
{ "items": [], "page": 1, "per_page": 100, "total_count": 0,
  "reason": "app_not_installed",
  "install_url": "https://github.com/apps/oss-contributor-ai/installations/new" }
```

| `reason` | Meaning | `install_url` |
|---|---|---|
| `app_not_installed` | The user has no installation of the App | `https://github.com/apps/$GITHUB_APP_SLUG/installations/new`, or `null` when `GITHUB_APP_SLUG` is unset |
| `no_repositories_granted` | Installed, but no repositories are selected | The installation's settings page (`https://github.com/settings/installations/{id}`) |

`reason` is absent when repositories are returned. The web app shows an "Install the GitHub app on your repositories" call to action instead of the generic empty state.

Optional API setting: `GITHUB_APP_SLUG`, the public slug from `https://github.com/apps/<slug>`.

### Owner action: give this project its own GitHub App

On 2026-12-05 the GitHub authorize screen said "continue to **Artificial Human - Sky**". This project is reusing another project's GitHub App, which is not installed on the owner's repositories, so the connected repository list was empty. Engineers must not create, rename or reconfigure the App or rotate its secrets. The owner does these steps:

1. GitHub → Settings → Developer settings → GitHub Apps → **New GitHub App**. Name: **OSS Contributor AI**.
2. Homepage URL: the web origin. Callback URL: exactly `GITHUB_OAUTH_REDIRECT_URI` (`https://<api-host>/api/v1/auth/github/callback`). Turn on **Request user authorization (OAuth) during installation** and keep **Expire user authorization tokens** on.
3. Webhook: turn it off unless a webhook receiver is deployed.
4. Repository permissions (least privilege): Metadata: read; Contents: read & write; Issues: read & write; Pull requests: read & write. Account permissions: none.
5. "Where can this GitHub App be installed?": **Any account**, if other users will sign in; otherwise **Only on this account**.
6. Create the App, generate a client secret, then set these on the API service: `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` and `GITHUB_APP_SLUG` (for example `oss-contributor-ai`). Existing users must sign in again, because tokens from the old App will not work with the new one.
7. Install the App on your account (`https://github.com/apps/<slug>/installations/new`) and choose **All repositories** or the ones you want to use.
8. Verify: `GET /api/v1/github/connected/repositories?per_page=100&visibility=all` returns your repositories without a `reason`.
9. After confirming nothing else depends on it, remove this deployment's callback URL from the "Artificial Human - Sky" App.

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
