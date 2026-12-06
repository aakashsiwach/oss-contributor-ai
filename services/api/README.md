# OSS Contributor AI — API service

FastAPI service for GitHub discovery and saved contribution opportunities. Endpoint details are in [`API_CONTRACT.md`](API_CONTRACT.md). The authentication plan is in [`docs/AUTH_ASSESSMENT.md`](docs/AUTH_ASSESSMENT.md).

## Local development

```bash
cd services/api
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

## Configuration

| Variable | Required | Description |
| --- | --- | --- |
| `DATABASE_URL` | For saved opportunities | PostgreSQL URL, e.g. a Neon URL `postgresql://user:pass@host/db?sslmode=require`. `postgres://` and `postgresql://` are mapped to the psycopg 3 driver automatically. `sqlite:///./local.db` works for quick local experiments. When unset, `/api/v1/opportunities` returns `503` and discovery still works. |
| `CORS_ORIGINS` | No | Comma-separated allowed origins |
| `GITHUB_TOKEN` | No | Server-side token for higher GitHub search rate limits |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | For sign-in | GitHub App credentials (secret) |
| `GITHUB_OAUTH_REDIRECT_URI` | For sign-in | Must exactly match the GitHub App callback, e.g. `https://<frontend>/api/v1/auth/github/callback` |
| `FRONTEND_URL` | For sign-in | Where users land after sign-in or sign-out; also an allowed CSRF origin |
| `TOKEN_ENCRYPTION_KEY` | For sign-in | Comma-separated Fernet keys; the first encrypts and all decrypt (rotation). Generate: `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Secret. |
| `AUTH_REQUIRED` | No (default `false`) | `true` makes saved opportunities per-user and sign-in mandatory. Startup fails if sign-in is not fully configured. |
| `REQUIRE_USER_APPROVAL` | No (default `true`) | New accounts start `pending` until an admin approves them |
| `ADMIN_GITHUB_USER_IDS` | For admin access | Comma-separated **numeric** GitHub user ids granted admin + auto-approval. Never logins (renamable). Unset = no admins. |
| `RATE_LIMIT_TRUSTED_PROXY_HOPS` | Behind a proxy (default `0`) | Number of trusted proxies appending to `X-Forwarded-For`; `0` ignores the header. Set `1` on Render. |
| `SESSION_TTL_SECONDS` | No (default 7 days) | Absolute session lifetime, clamped to 5 min to 30 days |
| `SESSION_COOKIE_SECURE` | No (default `true`) | Set `false` only for local plain-http development |
| `SESSION_COOKIE_SAMESITE` | No (default `none`, or `lax` when `SESSION_COOKIE_SECURE=false`) | `lax`, `strict` or `none` (`none` requires `Secure`) |
| `GITHUB_API_URL`, `GITHUB_TIMEOUT_SECONDS` | No | Upstream GitHub REST overrides |
| `OPENROUTER_API_KEY`, `OLLAMA_BASE_URL`, `LLM_MODEL` | No | Stage 4 structured planner provider config (defaults to `deterministic-evidence`) |
| `SANDBOX_RUNNER_URL`, `SANDBOX_RUNNER_TOKEN`, `CODING_AGENT_DEFAULT`, `OPENHANDS_RUNTIME_URL` | For execution/validation | Isolated Stage 5 sandbox runner endpoint (`503` fail-closed when unset) |

An invalid `DATABASE_URL` scheme stops startup with an error that does not echo the URL.

Connection handling: the pool runs pre-ping health checks, recycles connections after 300 s (serverless Postgres closes idle connections), and uses a 10 s connect timeout. There is one session per request, and uncommitted work is rolled back on error.

## Database migrations

The schema is managed only by Alembic; the app never creates tables itself.

```bash
export DATABASE_URL=postgresql://...      # PowerShell: $env:DATABASE_URL = "..."
alembic upgrade head                      # apply
alembic downgrade -1                      # roll back one revision
alembic revision --autogenerate -m "..."  # after changing app/models.py; review the output
```

With Docker: `docker run --env DATABASE_URL=... <image> alembic upgrade head`.

## Tests

```bash
pytest
ruff check . && ruff format --check .
```

Database tests run against a fresh, migrated SQLite file per test by default. To run the same suite against PostgreSQL, point `TEST_DATABASE_URL` at a **disposable** database. Each test migrates it up and back down to base.

```bash
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/oss_test pytest
```

GitHub is always mocked; no test reaches the real API.
