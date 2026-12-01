# ADR-0002: PostgreSQL with SQLAlchemy 2 and Alembic

- **Status:** Accepted (implemented in PR #6, deployed)
- **Date:** 2026-12-01

## Context
The roadmap names PostgreSQL for users, opportunities, findings, task runs, approvals, PRs and audit events. The deployment uses Neon (serverless PostgreSQL).

## Decision
- SQLAlchemy 2 ORM with the psycopg 3 driver, using synchronous sessions in FastAPI's threadpool.
- `DATABASE_URL` is normalized to `postgresql+psycopg://`. The pool uses pre-ping, a 300 s recycle (Neon closes idle connections) and a 10 s connect timeout.
- The schema changes only through Alembic migrations. The app never calls `create_all`. Migrations must be reversible, and a test asserts that the migrated schema equals the models.
- The test suite runs against SQLite by default and against PostgreSQL via `TEST_DATABASE_URL`. **CI runs both** (see the CI workflow).

## Alternatives
Async SQLAlchemy (more complexity, no current need). An ORM-less approach (more hand-written SQL, weaker migration tooling).

## Consequences
Portable types only, unless a Postgres-specific feature is justified. Long-running work must not hold request-scoped sessions.
