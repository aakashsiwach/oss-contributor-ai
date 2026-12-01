# OSS Contributor AI — Backend API Contract (Stage 1)

Base URL (local development): `http://localhost:8000`  
OpenAPI / Swagger UI: `http://localhost:8000/docs`

> **Compatibility guarantee:** All changes on `agent/claude-backend` preserve backward compatibility with the existing `stage-1/github-discovery` frontend (`apps/web/app/discovery-dashboard.tsx`). New query parameters (`page`, `sort`, `order`) and response metadata fields (`page`, `per_page`, `incomplete_results`) are strictly additive.

---

## CORS & Headers

- Allowed origins are configured via `CORS_ORIGINS` (default: `http://localhost:3000,http://127.0.0.1:3000`).
- Allowed HTTP methods: `GET`.
- Exposed headers: `Retry-After` (sent on `429 Too Many Requests` when GitHub provides rate-limit timing).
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

## Error Format

Application/upstream errors return JSON with a `detail` string (compatible with `payload?.detail` in `apps/web/app/discovery-dashboard.tsx`):

```json
{
  "detail": "GitHub API rate limit exceeded. Retry after 45 seconds."
}
```

### Status Codes

| Status | Meaning | Notes |
| --- | --- | --- |
| `422` | Validation error | FastAPI query/pagination validation (standard `detail` array) or invalid GitHub search qualifier (`{"detail": "Invalid GitHub search query: ..."}`). |
| `429` | GitHub rate limit exceeded | Includes `Retry-After` response header (seconds) when provided by GitHub. |
| `502` | GitHub upstream failure | Unreachable GitHub API, upstream 5xx/401/403, or malformed upstream response. Never exposes tokens or internal traces. |
| `504` | GitHub API timeout | Upstream GitHub request exceeded configured timeout (`GITHUB_TIMEOUT_SECONDS`, default `15.0`s). |
