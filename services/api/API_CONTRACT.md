# OSS Contributor AI — Backend API Contract

Base URL (local development): `http://localhost:8000`  
OpenAPI / Swagger UI: `http://localhost:8000/docs`

> **Compatibility guarantee:** Changes preserve backward compatibility with the existing discovery frontend (`apps/web/app/discovery-dashboard.tsx`). New query parameters (`page`, `sort`, `order`, and the structured filters in §2–3) and response metadata fields (`page`, `per_page`, `incomplete_results`) are strictly additive; omitting them yields the previous behavior. The saved-opportunity endpoints (§4) are new.

---

## CORS & Headers

- Allowed origins are configured via `CORS_ORIGINS` (default: `http://localhost:3000,http://127.0.0.1:3000`).
- Allowed HTTP methods: `GET`, `POST`, `PUT`, `DELETE`. Credentials (cookies) are allowed for the listed origins; credentials are never enabled when `CORS_ORIGINS` contains `*`.
- Exposed headers: `Retry-After` (sent on `429 Too Many Requests` when GitHub provides rate-limit timing) and `Location` (sent on `201`/`409` from `POST /api/v1/opportunities`).
- `GITHUB_TOKEN` (optional server-side env var) increases GitHub Search API rate limits from 10 to 30 requests/minute without exposing credentials to the client.

---

## 1. Health Check

`GET /health`

### Response (`200 OK`)

```json
{
  "status": "ok",
  "service": "oss-contributor-api"
}
```

---

## 2. Search Public Repositories

`GET /api/v1/github/repositories`

### Query Parameters

| Parameter | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| `q` | `string` | Yes | — | 2–200 chars after whitespace trim; no control chars | GitHub repository search query (e.g., `language:python stars:>100`) |
| `per_page` | `integer` | No | `10` | `1 <= per_page <= 30` | Items per page |
| `page` | `integer` | No | `1` | `1 <= page <= 100`; `(page - 1) * per_page < 1000` | 1-based page number |
| `sort` | `string` | No | `"updated"` | `"updated"`, `"stars"`, `"forks"`, `"help-wanted-issues"` | Sort field |
| `order` | `string` | No | `"desc"` | `"desc"`, `"asc"` | Sort direction |
| `language` | `string` | No | — | 1–50 chars: letters, digits, space, `+ # . -` | Appends `language:<value>` (quoted if it contains spaces) |
| `topic` | `string` | No | — | lowercase letters, digits, `-`; 1–50 chars | Appends `topic:<value>` |
| `min_stars` | `integer` | No | — | `0 <= min_stars <= 10,000,000` | Appends `stars:>=<value>` |
| `pushed_after` | `date` | No | — | `YYYY-MM-DD` | Appends `pushed:>=<date>` (recently active repositories) |
| `exclude_archived` | `boolean` | No | `false` | — | Appends `archived:false` when `true` |

Filters are validated against strict patterns and appended to `q` as GitHub search qualifiers, so they cannot inject additional qualifiers. Example: `?q=web&language=python&min_stars=100` is sent to GitHub as `web language:python stars:>=100`.

### Response (`200 OK`)

```json
{
  "total_count": 1,
  "page": 1,
  "per_page": 10,
  "incomplete_results": false,
  "items": [
    {
      "id": 101,
      "full_name": "tiangolo/fastapi",
      "description": "FastAPI framework",
      "html_url": "https://github.com/tiangolo/fastapi",
      "language": "Python",
      "stargazers_count": 80000,
      "open_issues_count": 42,
      "updated_at": "2026-12-01T10:00:00Z"
    }
  ]
}
```

### Empty Results (`200 OK`)

```json
{
  "total_count": 0,
  "page": 1,
  "per_page": 10,
  "incomplete_results": false,
  "items": []
}
```

---

## 3. Search Open Issues

`GET /api/v1/github/issues`

Automatically qualifies the query with `is:issue is:open` unless already present.

### Query Parameters

| Parameter | Type | Required | Default | Constraints | Description |
| --- | --- | --- | --- | --- | --- |
| `q` | `string` | Yes | — | 2–200 chars after whitespace trim; no control chars | GitHub issue search query (e.g., `good first issue`) |
| `per_page` | `integer` | No | `10` | `1 <= per_page <= 30` | Items per page |
| `page` | `integer` | No | `1` | `1 <= page <= 100`; `(page - 1) * per_page < 1000` | 1-based page number |
| `sort` | `string` | No | `"updated"` | `"updated"`, `"comments"`, `"created"` | Sort field |
| `order` | `string` | No | `"desc"` | `"desc"`, `"asc"` | Sort direction |
| `language` | `string` | No | — | same as repository search | Appends `language:<value>` |
| `label` | `string` (repeatable) | No | — | up to 5 values; each 1–50 chars, no quotes, backslashes, or control chars | Appends `label:<value>` per value. **All** labels must match (GitHub AND semantics). Example: `?label=good%20first%20issue&label=bug` |
| `repo` | `string` | No | — | `owner/name` | Appends `repo:owner/name` |
| `no_assignee` | `boolean` | No | `false` | — | Appends `no:assignee` (unclaimed issues) when `true` |
| `updated_after` | `date` | No | — | `YYYY-MM-DD` | Appends `updated:>=<date>` |

### Response (`200 OK`)

```json
{
  "total_count": 1,
  "page": 1,
  "per_page": 10,
  "incomplete_results": false,
  "items": [
    {
      "id": 5001,
      "number": 12,
      "title": "Improve API error handling",
      "html_url": "https://github.com/example/repo/issues/12",
      "state": "open",
      "repository_url": "https://api.github.com/repos/example/repo",
      "labels": ["good first issue", "help wanted"],
      "comments": 3,
      "updated_at": "2026-12-01T09:00:00Z"
    }
  ]
}
```

---

## 4. Saved Opportunities

Persisted in PostgreSQL (`DATABASE_URL`). If `DATABASE_URL` is not set, these endpoints return `503` and discovery keeps working. When `AUTH_REQUIRED=true`, records are strictly scoped per authenticated `user_id` (`C-AUTH-1`, §7); when `AUTH_REQUIRED=false` (default local mode), records form one shared workspace list.

### Opportunity object

| Field | Type | Notes |
| --- | --- | --- |
| `id` | `string` (UUID) | Server-generated identifier |
| `opportunity_type` | `"repository"` \| `"issue"` | |
| `github_id` | `integer` | GitHub's numeric id (`RepositoryItem.id` / `IssueItem.id`) |
| `github_url` | `string` | Canonical `https://github.com/{owner}/{repo}` or `.../issues/{number}` |
| `title` | `string` | Repository `full_name` or issue title |
| `repository_full_name` | `string` | Derived from `github_url` |
| `issue_number` | `integer` \| `null` | Derived from `github_url`; `null` for repositories |
| `description` | `string` \| `null` | |
| `language` | `string` \| `null` | |
| `labels` | `string[]` | |
| `state` | `"open"` \| `"closed"` \| `null` | Issues only |
| `created_at` | `string` (ISO 8601, UTC) | When it was saved |
| `updated_at` | `string` (ISO 8601, UTC) | |

### `POST /api/v1/opportunities`: save

Request body (unknown fields are rejected):

```json
{
  "opportunity_type": "issue",
  "github_id": 5001,
  "github_url": "https://github.com/example/repo/issues/12",
  "title": "Improve API error handling",
  "description": null,
  "language": null,
  "labels": ["good first issue", "help wanted"],
  "state": "open"
}
```

| Field | Required | Constraints |
| --- | --- | --- |
| `opportunity_type` | Yes | `"repository"` or `"issue"` |
| `github_id` | Yes | positive 64-bit integer |
| `github_url` | Yes | must match the type: `https://github.com/{owner}/{repo}` for repositories, `https://github.com/{owner}/{repo}/issues/{number}` for issues. A trailing slash on repository URLs is removed. |
| `title` | Yes | 1–500 chars after trimming; control characters become spaces |
| `description` | No | ≤ 2000 chars |
| `language` | No | ≤ 100 chars |
| `labels` | No | ≤ 50 labels, each 1–100 chars; duplicates removed |
| `state` | No | `"open"` / `"closed"`; issues only |

Mapping from search results: for a `RepositoryItem`, send `github_id=id`, `github_url=html_url`, `title=full_name`, `description`, `language`. For an `IssueItem`, send `github_id=id`, `github_url=html_url`, `title`, `labels`, `state`.

Responses:

- `201 Created`: the opportunity object, with a `Location` header pointing at the new resource.
- `409 Conflict`: the same GitHub object (`opportunity_type` + `github_id`) is already saved. The existing record is unchanged, and `Location` points at it.

  ```json
  { "detail": "This GitHub object is already saved.", "existing_id": "3f1c...-uuid" }
  ```

- `422`: validation error (standard FastAPI `detail` array).

### `GET /api/v1/opportunities`: list

| Parameter | Type | Default | Constraints |
| --- | --- | --- | --- |
| `type` | `string` | — | `"repository"` or `"issue"` |
| `page` | `integer` | `1` | `1–1000` |
| `per_page` | `integer` | `20` | `1–100` |

Sorted newest first.

```json
{
  "total_count": 1,
  "page": 1,
  "per_page": 20,
  "items": [
    {
      "id": "3f1c2d9e-7c1b-4d3a-9a51-0e6c2f1b8a77",
      "opportunity_type": "issue",
      "github_id": 5001,
      "github_url": "https://github.com/example/repo/issues/12",
      "title": "Improve API error handling",
      "repository_full_name": "example/repo",
      "issue_number": 12,
      "description": null,
      "language": null,
      "labels": ["good first issue", "help wanted"],
      "state": "open",
      "created_at": "2026-12-01T10:00:00Z",
      "updated_at": "2026-12-01T10:00:00Z"
    }
  ]
}
```

### `GET /api/v1/opportunities/{id}`: retrieve

`200` with the opportunity object. `404 {"detail": "Saved opportunity not found."}`. `422` if `id` is not a UUID.

### `DELETE /api/v1/opportunities/{id}`: remove

`204 No Content`. `404 {"detail": "Saved opportunity not found."}`. `422` if `id` is not a UUID. After deletion the same GitHub object can be saved again.

---

## 5. Opportunity Qualification (`GET /api/v1/github/qualify`)

Assesses whether a GitHub repository or open issue is active, licensed, unclaimed, and free of competing open PRs before starting work.

### Query Parameters

- `github_url` (required): Canonical `https://github.com/{owner}/{repo}` or `https://github.com/{owner}/{repo}/issues/{number}`. Non-GitHub or malformed URLs return `422`.

### Response (`200 OK`)

Returns `{ github_url, target_type, repository_full_name, issue_number, readiness_tier ("ready" | "caution" | "avoid"), score (0..100), signals: [{ id, label, status ("pass" | "warn" | "fail"), detail }], competing_prs: [{ number, title, html_url }], warnings: string[], checked_at }`.

---

## 6. Repository Inspection & Dependency Advisories (`/api/v1/contexts`)

Zero-execution repository inspection (ADR-0004): pins a commit SHA via GitHub REST API, builds a path-sanitized repo map, extracts manifest/workflow hints, fetches untrusted docs (`README`, `CONTRIBUTING`, `AGENTS.md`, `LICENSE`), and queries OSV.dev (`POST https://api.osv.dev/v1/querybatch`) for pinned manifest dependencies. Persisted in PostgreSQL (`repo_contexts`, migration `0002`; per-user `user_id` scoping in migration `0003` when `AUTH_REQUIRED=true`).

- `POST /api/v1/contexts` — Body: `{ "github_url": str, "opportunity_id"?: uuid, "ref"?: str }` → `201 Created` (`RepoContextResponse` with `commit_sha`, `trust_warning`, `osv_status`, `detected_stack`, `repo_map`, `project_docs`, `dependencies`, `vulnerabilities`). Requires session (`401`) and CSRF header (`403`) when `AUTH_REQUIRED=true`.
- `GET /api/v1/contexts` — Query: `repository_full_name?`, `opportunity_id?`, `page` (`1..1000`), `per_page` (`1..100`) → `200 OK` (`RepoContextListResponse`). Scoped per user when `AUTH_REQUIRED=true`.
- `GET /api/v1/contexts/{id}` → `200 OK` or `404`.
- `DELETE /api/v1/contexts/{id}` → `204 No Content` or `404`. Requires CSRF header when `AUTH_REQUIRED=true`.

---

## 7. Authentication (contract `C-AUTH-1`)

GitHub sign-in uses the GitHub App web flow with PKCE and a server-side session cookie. GitHub tokens never reach the browser. Design: `docs/AUTH_ASSESSMENT.md`.

### Rollout flag

| `AUTH_REQUIRED` | Saved-opportunity behavior |
| --- | --- |
| `false` (default) | Unchanged: one shared list, no sign-in, no CSRF header needed. |
| `true` | Every `/api/v1/opportunities*` call needs a session (`401` otherwise). Each user sees and modifies only their own records; another user's id returns `404`. `POST`/`DELETE` also need the CSRF header (`403` otherwise). Records saved while the flag was `false` are hidden, not deleted. Each user can save a given GitHub object once (`409`), and different users can save the same object. |

### Browser requirements

- Send every API request with `credentials: "include"`.
- On every `POST`/`DELETE` while signed in, send the header `X-Requested-With: oss-contributor-ai`. If the browser sends an `Origin` header, it must be in `CORS_ORIGINS` or equal to `FRONTEND_URL`.
- Start sign-in with a **top-level navigation** (a link or `window.location`) to `/api/v1/auth/github/login`, never with `fetch`.
- The session cookie is `oca_session` (`HttpOnly`, `Path=/`, `SameSite=Lax` by default, `Secure` in production). The frontend cannot and need not read it.
- In production, serve the API through the frontend's domain (a Next.js rewrite of `/api/*`) so the cookie is first-party (agreed option (a)).

### `GET /api/v1/auth/config`

`200 {"enabled": true, "required": false}`. `enabled` means sign-in is configured on the server; `required` reflects `AUTH_REQUIRED`. Use it to decide whether to show the sign-in UI.

### `GET /api/v1/auth/github/login`

`302` to GitHub's authorize page. Sets a short-lived (10 min) encrypted `oca_oauth` cookie holding `state` and the PKCE verifier. `503 {"detail": "GitHub sign-in is not configured on this server."}` when not configured.

### `GET /api/v1/auth/github/callback`

GitHub redirects here; the frontend never calls it directly. It always answers `302`:

- Success: to `FRONTEND_URL`, with the `oca_session` cookie set.
- Failure: to `FRONTEND_URL/?auth_error=<code>`, with no session.

| `auth_error` | Meaning |
| --- | --- |
| `access_denied` | The user cancelled on GitHub. |
| `invalid_state` | Missing, expired (>10 min), tampered or mismatched login state. Start again. |
| `authorization_failed` | GitHub returned another authorization error. |
| `exchange_failed` | GitHub rejected the code exchange. |
| `identity_failed` | Could not read the GitHub profile. |
| `github_unavailable` | GitHub could not be reached. |

### `GET /api/v1/auth/me`

`200 {"id": "uuid", "github_login": "octocat", "avatar_url": "https://..." | null}`, or `401 {"detail": "Authentication required."}`. Sent with `Cache-Control: no-store`.

### `POST /api/v1/auth/logout`

`204`; clears the cookie and revokes the session server-side. Requires the CSRF header when a session cookie is present (`403` otherwise). Idempotent: returns `204` when already signed out.

---

## 8. AI Task Planning & Lifecycle (`/api/v1/tasks`)

Stage 4 bounded contribution task persistence (`contribution_tasks`, `task_audit_events`, migration `0004`), server-enforced 16-state transition machine, and provider-neutral structured task planner (`deterministic-evidence`, `openrouter`, `ollama`). Scoped per user when `AUTH_REQUIRED=true` (`401`/`403`/`404`).

- `POST /api/v1/tasks` — Body: `{ "context_id": uuid, "opportunity_id"?: uuid, "github_url"?: str, "title": str, "task_description"?: str, "allowed_paths"?: str[], "budget"?: ExecutionBudget }` → `201 Created` (`TaskDetailResponse`, state `"created"`, pinned `commit_sha`, `audit_events`).
- `GET /api/v1/tasks` — Query: `state?`, `repository_full_name?`, `page` (`1..1000`), `per_page` (`1..100`) → `200 OK` (`TaskListResponse`).
- `GET /api/v1/tasks/{task_id}` → `200 OK` (`TaskDetailResponse`) or `404`.
- `POST /api/v1/tasks/{task_id}/plan` — Re-qualifies target issue via GitHub REST, validates command/path policies, distinguishes `confirmed_facts` vs `assumptions`, and transitions to `"awaiting_execution"` or `"rejected"` (`409` on invalid transition).
- `POST /api/v1/tasks/{task_id}/execute` — Body: `{ "agent"?: "mini-swe-agent" | "openhands" }`. Fails closed with `503` if `SANDBOX_RUNNER_URL` is unset (never runs repo code on API host). Delegates to `CodingAgent` in isolated sandbox, enforces token/time budget + `ScopeViolationError` checks on changed files, stores SHA-256 `patch_metadata`, and transitions to `"validating"`.
- `POST /api/v1/tasks/{task_id}/retry` — Increments `retry_count` (enforcing `budget.max_retries`, `409` at cap) and transitions retryable `"failed"`/`"revision_requested"` tasks back to `"awaiting_execution"` (when a plan already exists) or `"created"` (when planning failed before generating a plan).
- `POST /api/v1/tasks/{task_id}/cancel` → Cancels active sandbox run (if running) and transitions task to `"cancelled"` (`409` if already terminal).
- `DELETE /api/v1/tasks/{task_id}` → Removes terminal or non-executing task records for Stage 9 data-retention cleanup (`409` if currently `planning`, `executing`, or `validating`).

---

## 9. Stage 5 Sandbox Lifecycle & Patch Validation (`/api/v1/sandbox/workspaces`, `/validate`)

Persisted disposable sandbox workspace tracking (`sandbox_workspaces`, migration `0005`). Security policy implemented in `services/sandbox/container_policy.py` (`--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, `--read-only`, `--network=none`, non-root UID `65532`, PID/memory/CPU limits).

- `POST /api/v1/tasks/{task_id}/validate` — Runs static diff secret scanner, patch quality/scope checks, and isolated sandbox command execution (`SANDBOX_RUNNER_URL`, failing closed `503` if unset). Destroys workspace cleanly (`cleanup_verified`) and transitions to `"awaiting_review"` or `"revision_requested"`.
- `GET /api/v1/sandbox/workspaces` / `GET /api/v1/sandbox/workspaces/{workspace_id}` — Scoped workspace lifecycle, logs, and resource usage records.
- `POST /api/v1/sandbox/workspaces/{workspace_id}/destroy` — Idempotent workspace destruction & cleanup verification.

---

## 10. Stage 6 Human Review & Explicit Approval (`/api/v1/tasks/{task_id}/approve`, `/reject`, `/revise`)

- `GET /api/v1/tasks/{task_id}/approvals` → Immutable approval/rejection/revision audit history (`task_approvals`, migration `0006`).
- `POST /api/v1/tasks/{task_id}/approve` — Requires `awaiting_review` state, exact matching `patch_sha256` (`409` on mismatch), and passed Stage 5 validation (or `waive_validation=true` with non-empty `waiver_reason`; secret/scope findings cannot be waived, `422`). Transitions task to `"approved"`.
- `POST /api/v1/tasks/{task_id}/revise` / `POST /api/v1/tasks/{task_id}/reject` — Requires non-empty `comment` and transitions `"awaiting_review"`/`"approved"` tasks to `"revision_requested"` or `"rejected"`.

---

## 11. Stage 7 Auditable Draft Pull Requests (`/api/v1/tasks/{task_id}/pull-request`, `/api/v1/pull-requests`)

- `POST /api/v1/tasks/{task_id}/pull-request` — Single audited write gateway (`github_pr_service.py`). Re-verifies `"approved"` task state and matching `TaskApproval.patch_sha256` immediately before writing (`409` otherwise), prevents duplicate PRs (`409` with `existing_id`), creates fork/branch/commit and **draft** PR (`draft=true`), never auto-merges, and transitions task to `"completed"`.
- `GET /api/v1/pull-requests` — Scoped list of contribution PRs (`pull_requests`, migration `0006`).
- `POST /api/v1/pull-requests/{pr_id}/sync` — Synchronizes PR state (`open`/`merged`/`closed`) and CI commit status via GitHub REST API.

---

## 12. Stages 8 & 9 Preferences, ADR-0005 Job Queue & Metrics (`/api/v1/preferences`, `/api/v1/jobs`, `/api/v1/metrics`)

- `GET` / `PUT /api/v1/preferences` — Per-user preferred languages, topics, excluded repositories, `daily_task_limit` (`429` enforcement), default token/timeout budgets, `schedule_enabled`/`schedule_cron`, and `retention_days`.
- `GET` / `POST /api/v1/jobs`, `POST /api/v1/jobs/run-next`, `POST /api/v1/jobs/{job_id}/cancel` — PostgreSQL-backed durable queue (`background_jobs`, migration `0006`, `FOR UPDATE SKIP LOCKED` on PostgreSQL) supporting idempotency keys, capped backoff retries, dead-lettering, and `scheduled_discovery`, `pr_status_sync`, and `retention_cleanup` jobs (worker CLI: `python -m app.worker`).
- `GET /api/v1/metrics` — Scoped task completion, validation pass, PR merge/close, token, runtime, and cost totals.

---

## 13. Per-user AI Provider Connections (`/api/v1/ai/providers`)

All provider routes require an authenticated, approved user. Reads and writes are scoped to the current user ID. Writes require the same CSRF header as other cookie-authenticated mutations: `X-Requested-With: oss-contributor-ai`. `GET /api/v1/ai/providers/status` reports the configured server execution mode as `{ "execution_mode": "FREE_MODE" | "AI_MODE", "enabled": boolean }` without exposing secrets.

Supported providers (`ProviderName`): `openrouter`, `anthropic`, `openai`, `gemini`, `groq`, `mistral`, `deepseek`, `xai`, `together`, `ollama`, and `freellmapi`. Any other path value returns `422`. Provider credentials are encrypted with the application's `TOKEN_ENCRYPTION_KEY` key ring. Raw API keys and ciphertext are never returned by these routes.

- `GET /api/v1/ai/providers/registry` (**new, additive**): lists the supported providers so the UI can render them. Item: `{ "id", "label", "kind": "openai_compatible" | "anthropic" | "ollama", "requires_api_key", "key_placeholder", "key_url", "default_model", "description" }`. `default_model` may be `""`, in which case the user should pick from the catalog.
- `GET /api/v1/ai/providers`: lists only the current user's connections. Each item includes `provider`, `label` (**new, additive**), `configured`, `enabled`, `selected_model`, `priority`, `key_hint`, `last_validation_status`, `last_validated_at`, and (for Ollama/FreeLLMAPI) the configured `base_url`.
- `PUT /api/v1/ai/providers/{provider}`: creates or replaces the current user's provider configuration. Body: `{ "provider": ProviderName, "api_key"?: string, "base_url"?: string, "selected_model": string, "priority"?: integer, "enabled"?: boolean }`.
  - `api_key` is required on the first save for every provider except Ollama. It may be omitted on later updates to keep the stored key.
  - `base_url` is accepted only for Ollama and FreeLLMAPI; fixed-host providers return `422` if one is sent. FreeLLMAPI requires a user-owned public HTTPS endpoint ending in `/v1`.
  - `priority` is bounded to `0..1000` (default `100`); lower values are tried first.
- `POST /api/v1/ai/providers/{provider}/models/preview` (**new, additive**; requires CSRF): body `{ "api_key"?: string, "base_url"?: string }`. Returns the same shape as `GET .../models`, using credentials that have **not** been saved, so the user can pick a real model before the first save. The key is used for that single request and is never stored or logged. If `api_key` is omitted, the saved key is used.
- `POST /api/v1/ai/providers/{provider}/validate`: tests the stored credentials by fetching the live catalog, then checks that `selected_model` is in it. Failures return actionable messages that never include provider response bodies or keys:

  | Cause | HTTP | `last_validation_status` |
  |---|---|---|
  | Key rejected (provider 401), billing problem (402) or no access (403) | `422` | `invalid_credentials` |
  | Endpoint or model not found (404) | `422` | `failed` |
  | Provider rate limit or quota exhausted (429) | `429` | `failed` |
  | Provider 5xx or unreachable | `502` | `failed` |
  | Provider timed out | `504` | `failed` |
  | Key works but `selected_model` is not in the catalog | `422` | `invalid_model` |

- `GET /api/v1/ai/providers/{provider}/models`: retrieves a provider-sourced catalog (at most 500 items) for the current user's enabled connection. Free/paid flags appear only when the provider returns pricing (OpenRouter and FreeLLMAPI); Anthropic models are marked paid, and only `active` models are listed.
- `DELETE /api/v1/ai/providers/{provider}`: deletes only the current user's connection.

### Network and execution constraints

- Fixed-host providers use HTTPS endpoints compiled into `app/provider_adapters.py` (OpenRouter `https://openrouter.ai/api/v1`, OpenAI `https://api.openai.com/v1`, Gemini `https://generativelanguage.googleapis.com/v1beta/openai`, Groq `https://api.groq.com/openai/v1`, Mistral `https://api.mistral.ai/v1`, DeepSeek `https://api.deepseek.com`, xAI `https://api.x.ai/v1`, Together `https://api.together.xyz/v1`). Anthropic is called through the official `anthropic` Python SDK on its default endpoint. Ollama and FreeLLMAPI use a per-user configurable HTTPS endpoint and are subject to public-IP/DNS validation; production egress filtering remains required to reduce DNS rebinding/metadata risks.
- Generation requests a JSON object: OpenAI-compatible providers get `response_format: json_object` (retried once without it if the model rejects it with `400`), and every provider's system prompt asks for JSON only. Output is parsed tolerantly (Markdown fences and preambles are stripped). An Anthropic `refusal` stop reason fails the run without retrying.
- Cloud-configured Ollama and FreeLLMAPI endpoints must use HTTPS, omit URL credentials/query/fragment, and resolve only to public IP addresses. FreeLLMAPI endpoints must end in `/v1`. The endpoint is revalidated before provider catalog/validation and model-router use; redirects are disabled.
- DNS checks performed in application code do not completely eliminate DNS time-of-check/time-of-use races. Production use of user-supplied Ollama endpoints still requires an outbound egress firewall/proxy that blocks private, loopback, link-local, and cloud-metadata networks. Treat that infrastructure control as a release gate.
- Signed-in task planning and coding use only the authenticated user's enabled provider rows. If no provider is configured, planning falls back to deterministic evidence and coding is rejected until the user connects a provider. Process-wide provider keys are not used for signed-in tasks.
- Model routing uses ascending per-user priority, bounded retries (only transient network, HTTP 429 and HTTP 5xx failures), a total inference timeout, and an output-token cap. Usage metadata (provider/model, latency, attempts, fallback, token counts and provider-reported cost) is recorded without prompts or secrets. Cost is only measurable when the provider returns a cost field; Ollama usage reports tokens but not a currency cost.

Example safe connection status:

```json
{
  "provider": "openrouter",
  "configured": true,
  "enabled": true,
  "selected_model": "openai/gpt-4o-mini",
  "priority": 0,
  "key_hint": "a1b2",
  "last_validation_status": "valid",
  "last_validated_at": "2026-12-02T12:00:00Z",
  "base_url": null
}
```

---

## 14. Per-user AI Agent Profiles (`/api/v1/ai/agents`)

All agent-profile routes require an authenticated, approved user. Writes require `X-Requested-With: oss-contributor-ai`. Every profile and run-history query is scoped by the signed-in user's ID.

The registry is fixed to seven role types: `research`, `issue_qualification`, `repository_analysis`, `planning`, `coding`, `testing`, and `code_review`.

- `GET /api/v1/ai/agents` — Returns the role registry and the current user's saved profile settings. Roles without a saved profile are returned as disabled and unconfigured.
- `PUT /api/v1/ai/agents/{role}` — Creates or replaces the current user's profile. Fields include `enabled`, `provider`, `model`, `instructions`, `allowed_tools`, `context_budget`, `max_output_tokens`, `max_wall_seconds`, `max_cost_usd`, and `fallback_enabled`. The provider must be connected and enabled by the same user. Tool selections must be a subset of the fixed role-specific allowlist.
- `DELETE /api/v1/ai/agents/{role}` — Deletes only the current user's profile; run history retains its metadata with a null profile reference.
- `POST /api/v1/ai/agents/{role}/test-run` — Performs a short model-only connectivity and instruction-isolation test. It executes no tools, repository code, or GitHub writes. The selected model is tried first; other user-owned providers are used only when the profile enables fallback. A provider-reported cost above the profile budget marks the run failed with `429` after the provider response is received.
- `GET /api/v1/ai/agents/{role}/runs` — Returns the latest 20 test-run metadata records for the current user and role.

Test-run history stores status, provider/model, latency, token counts, reported cost, an error code, and timestamps only. Prompts and model outputs are not persisted. A short output preview is returned only in the immediate test-run response.

Profile instructions are treated as untrusted configuration and cannot override platform safety rules. The allowlisted tool names are configuration for subsequent orchestration; this milestone's test-run does not invoke them. The current contribution workflow uses the integrated bounded Plan/Develop executors and registry-defined specialist instructions. Custom profiles remain optional overrides; multi-agent delegation across all specialist roles is still gated and is not implied by the profile registry.

---

## 15. Per-user model usage ledger

- `GET /api/v1/ai/agents/usage?limit=100` — Returns the authenticated user's content-free model usage history and aggregate totals. `limit` is bounded to `1..200` (default `100`). Each event may include workflow/task/profile identifiers, role, configured and served provider, requested and served model, nullable prompt/completion/total token counts, nullable reported cost and its source, latency, status, fallback flag, attempt count, normalized error code, and timestamp.
- Events are recorded for agent profile test-runs, task planning, and completed coding-agent invocations. Failed calls are recorded only when the invocation boundary was reached; unavailable upstream usage values remain `null` rather than being estimated or fabricated.
- The ledger never persists prompts, completions, source code, API keys, authorization headers, or raw provider payloads. Rows are scoped to the current user and stored in `model_usage_events` (migration `0021`).

## 16. Engineering insights: builds, pull requests, and quality evidence

These endpoints always require a signed-in GitHub user, even when the legacy `AUTH_REQUIRED` compatibility flag is disabled for shared saved-opportunity routes. Build snapshots and quality evidence are scoped to that user's ID. GitHub REST reads use the connected user's credential when available; no platform-wide GitHub token is used for signed-in reads.

- `GET /api/v1/insights/builds?repository=owner/repository&per_page=20&page=1` — Retrieves recent GitHub Actions workflow runs for a repository the user can access, upserts owner-scoped snapshots in `github_build_runs`, and returns normalized run status, conclusion, event, branch, head SHA, run number/attempt, timestamps, and GitHub URL.
- `GET /api/v1/insights/builds/{run_id}/jobs?repository=owner/repository` — Returns workflow jobs and individual step status. The repository is validated and GitHub authorizes the read.
- `GET /api/v1/insights/builds/{run_id}/jobs/{job_id}/logs?repository=owner/repository` — Verifies the job belongs to the requested run before retrieving logs. The short-lived signed GitHub redirect URL is not exposed to the browser; log content is bounded/truncated by the API.
- `GET /api/v1/insights/pull-requests?state=open|closed|all&per_page=30` — Lists pull requests authored by the connected GitHub identity, including contributions opened outside this application.
- `GET /api/v1/insights/pull-requests/{repository_owner}/{repository_name}/{number}` — Returns PR state (including draft/merged metadata), submitted reviews, issue discussion comments, inline code-review comments (including file path, line and diff context), commits, and head commit check-runs for the selected PR.
- `GET /api/v1/insights/quality` — Aggregates the current user's persisted repository-context evidence: repositories/scan records, observed dependencies, severity counts, and up to 200 dependency-advisory/static-analysis findings. Finding records may include package/version, advisory URL/fixed versions, scanner rule/category, confidence, file/line, evidence, remediation, and caveats. Scanner outputs remain unconfirmed investigation signals unless independently reproduced.

The dashboard renders these read-only views in the mounted **Builds & Quality** workspace tab. GitHub Actions build and pull-request activity are upstream snapshots; repository quality is based on saved inspection evidence and does not run arbitrary repository code during dashboard rendering. Severity rollups normalize OSV `MODERATE` to `medium` and map CVSS v3/v4 numeric scores to the corresponding severity bucket; the original raw finding severity remains in each finding record.

---

## Error Format

Every error response is JSON with a `detail` field, including unexpected server errors. `detail` is a string, except for request validation errors, where it is FastAPI's array of `{type, loc, msg, input, ...}` objects. Error responses carry CORS headers, so browsers can read them.

```json
{
  "detail": "GitHub API rate limit exceeded. Retry after 45 seconds."
}
```

### Status Codes

| Status | Meaning | Notes |
| --- | --- | --- |
| `401` | Not signed in | `{"detail": "Authentication required."}`: `/auth/me`, and opportunity endpoints when `AUTH_REQUIRED=true`. |
| `403` | CSRF check failed | Signed-in `POST`/`DELETE` without the `X-Requested-With: oss-contributor-ai` header, or with a disallowed `Origin`. |
| `404` | Not found | Saved opportunity id does not exist. |
| `409` | Duplicate | Saved opportunity already exists; body also contains `existing_id`. |
| `413` | Payload too large | Request body over 64 KiB, rejected before parsing: `{"detail": "Request body is too large."}`. |
| `422` | Validation error | FastAPI query/pagination validation (standard `detail` array) or invalid GitHub search qualifier (`{"detail": "Invalid GitHub search query: ..."}`). |
| `429` | GitHub rate limit exceeded | Includes `Retry-After` response header (seconds) when provided by GitHub. |
| `502` | GitHub upstream failure | Unreachable GitHub API, upstream 5xx/401/403, or malformed upstream response. Never exposes tokens or internal traces. |
| `500` | Internal error | Unexpected failure, including non-transient database errors (such as a schema mismatch): `{"detail": "Internal server error."}`. Retrying will not help; the incident is logged server-side. |
| `503` | Database unavailable | Saved-opportunity endpoints only: `DATABASE_URL` not configured, or a transient database failure (connection lost, pool exhausted, timeout). Safe to retry. Never exposes connection details. |
| `504` | GitHub API timeout | Upstream GitHub request exceeded configured timeout (`GITHUB_TIMEOUT_SECONDS`, default `15.0`s). |


## MCP personal access tokens and Streamable HTTP

The MCP protocol endpoint is mounted at `/mcp/` and uses Streamable HTTP (JSON responses, stateless transport). It requires `Authorization: Bearer ossmcp_...`; tokens are issued through the signed-in workspace API and are never returned again after the initial creation response.

### Token management
- `GET /api/v1/mcp/tokens` — list current user's token metadata (no raw token).
- `POST /api/v1/mcp/tokens` — create a token; requires workspace session, CSRF header, approved access, token name, one or more scopes, and an expiry between 1 and 90 days. The raw token is returned only once.
- `DELETE /api/v1/mcp/tokens/{token_id}` — revoke a token owned by the current user; requires workspace session and CSRF header.

Allowed scopes: `tasks:read`, `tasks:write`, `repository:read`, `ci:read`, `workflow:run`, `workflow:control`, `tasks:approve`, `github:write`. A user may hold at most five active tokens. The database stores only a SHA-256 token hash. Expired, revoked, or unapproved-user tokens are rejected on every MCP request.

### MCP tools

Task management:
- `create_contribution_task` (`tasks:write` + `repository:read`) — accepts a repository full name, open issue number, title, optional description, optional safe paths and optional Git ref. It verifies the issue is open (and not a pull request), inspects the repository without executing its code, stores a commit-pinned context, and creates an owner-scoped task through the existing task store. Duplicate active tasks and daily quotas are enforced by the existing service.
- `list_my_tasks` (`tasks:read`) — supports state and repository filters plus bounded pagination; returns task and workflow state.

Read tools:
- `get_pipeline_status`, `debug_task` (`tasks:read`). `debug_task(task_id)` returns an owner-scoped, bounded diagnostic snapshot of the saved plan and approved paths, phase attempts/evidence, audit events, queue leases, checkpoint metadata, sandbox lifecycle, content-free model usage, validation, approvals, PR/submission state, and latest synchronized CI. It deliberately excludes prompts, patch/diff bodies, binary contents, credentials, and authorization headers.
- `inspect_repository_context`, `read_scoped_source_files` (`repository:read`); source files are pinned to the task's commit and limited to approved task paths.
- `get_recent_ci_runs`, `get_ci_job_logs` (`ci:read`); logs are available only for repositories in the user's task history and are bounded/redacted.
- `get_repository_health` (`ci:read`) — reads live GitHub Actions workflow runs, active jobs/steps, recent failures and default-branch commit check-runs for any repository the connected GitHub account can access; does not require a saved task or prior dashboard sync. Returns bounded status metadata only, not log contents.

Task creation never writes to the upstream repository or starts an agent workflow. It creates a saved task and pinned repository context only; the caller must explicitly re-plan and start the pipeline. The tool requires both MCP scopes, uses the authenticated user's GitHub credential for read-only checks, and returns no issue body or repository file contents. The existing duplicate-task, owner-isolation and daily-quota rules remain authoritative.

Planning and recovery tools:
- `replan_task` (`workflow:run`) — accepts one to 25 unique, safe repository-relative paths, validates the task's pinned context, and regenerates its plan. It refuses to run while a workflow is active and does not execute code or write source files.

Workflow control tools:
- `approve_task_patch` (`tasks:approve`) — records the authenticated user's explicit approval against the exact validated patch SHA-256; validation/waiver policy remains enforced.\n- `submit_approved_task_pr` (`github:write`) — submits only an approved task's existing patch through the audited GitHub write gateway, creating a draft PR on the authenticated user's fork. It cannot accept arbitrary file contents or bypass patch integrity checks.\n- `start_pipeline` (`workflow:run`)
- `retry_failed_pipeline`, `pause_pipeline`, `resume_pipeline`, and `cancel_pipeline` (`workflow:control`)

Clients discover the current tool set through the MCP `tools/list` method after initialization; clients that cache tool schemas must refresh/reconnect after an API release. `debug_task` is a read-only diagnostic tool and requires only `tasks:read`; it does not start, retry, pause, resume, cancel, or re-plan a workflow. The write tools call the existing review service and audited GitHub PR gateway. They require explicit MCP consent, the authenticated user's GitHub `public_repo`/`repo` scope, ownership of the task, and the approved patch hash. Commits are generated only from the validated task patch and pull requests are always drafts. The workflow tools call the existing contribution orchestrator. They do not bypass AI_MODE, task ownership, retry budgets, sandbox isolation, validation, patch approvals, GitHub write authorization, or the configured submission policy. No direct file-write, arbitrary-command, or auto-merge tool is exposed.


### MCP task plan recovery

The `replan_task` tool requires `workflow:run`, validates one to 25 unique repository-relative paths against the task's pinned repository context, and regenerates the plan without starting a sandbox or writing source files. It refuses to mutate a task while a workflow stage is running.
## Owned-repository CI health

### GET /api/v1/insights/owned-repositories/ci-health/scan

Refreshes recent GitHub Actions status for repositories personally owned by the authenticated GitHub account.

Optional query parameter:

| Parameter | Type | Default | Constraints | Description |
| --- | --- | --- | --- | --- |
| `per_repository` | integer | `5` | 1–10 | Maximum recent workflow runs inspected per repository. |

Ownership and limits:
- Resolves the authenticated GitHub login from `GET /user`.
- OAuth credentials use `GET /user/repos?affiliation=owner`; the result is filtered again by the authenticated owner login.
- GitHub App user-to-server credentials enumerate accessible installation repositories and filter by the authenticated owner login. Organization and collaborator repositories are excluded.
- Scans at most 100 owned repositories per request and uses at most four concurrent Actions-run requests.
- Checks the repository default branch only. It does not infer that a repository is healthy if GitHub Actions is unavailable or access is denied.

Response (`200 OK`):

```json
{
  "account": "octocat",
  "repositories_scanned": 1,
  "repository_limit": 100,
  "truncated": false,
  "counts": {
    "healthy": 1,
    "failing": 0,
    "in_progress": 0,
    "no_workflows": 0,
    "unavailable": 0
  },
  "items": [
    {
      "repository": "octocat/example",
      "default_branch": "main",
      "state": "healthy",
      "reason": null,
      "latest_run": {
        "id": 123,
        "name": "CI",
        "status": "completed",
        "conclusion": "success",
        "html_url": "https://github.com/octocat/example/actions/runs/123",
        "created_at": "2026-12-15T10:00:00Z",
        "updated_at": "2026-12-15T10:05:00Z"
      }
    }
  ]
}
```

The state is one of `healthy`, `failing`, `in_progress`, `no_workflows`, or `unavailable`. A repository with no recent default-branch Actions runs is reported as `no_workflows`, not healthy. Run snapshots are upserted into the authenticated user's existing `github_build_runs` history. Existing `/api/v1/insights/builds`, `/jobs`, and `/jobs/{job_id}/logs` endpoints provide drill-down.

The scan is user-triggered and read-only with respect to GitHub. It does not create branches, commits, pull requests, code fixes, or merges, and it does not run on a recurring schedule. GitHub API rate-limit errors are returned with the upstream retry timing where available.


## Self-repository CI monitor

- `GET /api/v1/preferences` and `PUT /api/v1/preferences` include `ci_monitor_enabled`, `ci_monitor_cron` (UTC), and `ci_repair_enabled`. Both monitor and repair are disabled by default; monitoring is an explicit opt-in.
- The durable worker enqueues owner-scoped `ci_health_scan` jobs on the opted-in cron schedule. The scan uses the same owned-repository filtering and `github_build_runs` persistence as the existing owned-repository CI scan.
- `get_ci_monitor_status()` (MCP `ci:read`) reports settings and recent bounded scan summaries. `trigger_ci_health_scan()` (MCP `workflow:run`) queues an immediate scan when enabled.
- Actionable code/test and dependency failures can create a pinned repair workflow only when repair is opted in, `AI_MODE` is active and the sandbox runner is configured. It reuses the canonical contribution workflow and always uses `review_before_submit`; patch approval is required before the audited draft-PR gateway. Never auto-merge.
- See [Self-repository CI monitoring and bounded repair](../../docs/self-healing-ci.md) for limits, failure categories and operations.
