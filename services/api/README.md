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
| `GITHUB_API_URL`, `GITHUB_TIMEOUT_SECONDS` | No | Upstream overrides |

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
