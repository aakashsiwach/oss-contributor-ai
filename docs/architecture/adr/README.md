# Architecture Decision Records

Short records of significant decisions: context, decision, consequences. Status is one of `Proposed`, `Accepted`, `Superseded`. A `Proposed` ADR needs owner/supervisor acceptance (recorded in `docs/agent-coordination.md`) before work that depends on it is merged.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-postgresql-sqlalchemy-alembic.md) | PostgreSQL with SQLAlchemy 2 and Alembic | Accepted (implemented) |
| [0003](0003-github-app-auth-server-sessions.md) | GitHub App user auth with server-side sessions | Proposed |
| [0004](0004-repository-inspection-without-execution.md) | Repository inspection via GitHub archives, never executing code | Proposed |
| [0005](0005-postgres-job-queue.md) | PostgreSQL-backed job queue before Redis/Celery | Proposed |
| [0006](0006-sandbox-isolation.md) | Disposable sandbox isolation model | Proposed |
| [0007](0007-coding-agent-adapter.md) | Coding-agent adapter & single-agent selection | Accepted |
| [0008](0008-vercel-sandbox-control-plane.md) | Vercel Sandbox control-plane adapter & free-tier isolation boundary | Proposed |
| [0009](0009-setup-time-autonomy-policy.md) | Setup-time autonomy policy for contribution submission | Proposed |
| [0010](0010-freellmapi-gateway-and-usage-accounting.md) | FreeLLMAPI gateway adapter and model usage accounting | Accepted for staged implementation |

- [ADR-0012: Authenticated MCP debugging and workflow control](0012-authenticated-mcp-debugging.md) — add scoped MCP access to existing workspace and workflow services.
