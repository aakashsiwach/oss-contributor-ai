# Runbook: Database Recovery (Neon PostgreSQL)

## Preconditions
- Authoritative schema lives in `services/api/app/models.py` and Alembic revisions `0001`–`0007` (`services/api/migrations/versions/`).
- `services/api/Dockerfile` runs `alembic upgrade head` on startup before `uvicorn`.

## Detecting DB issues
- `GET /ready` returns HTTP `503` with `status: "not_ready"` and `database.status: "error"`.
- Render logs show `Database error ... (transient=True)` or `SQLAlchemyError`.

## Recovery procedures

### 1. Failed migration during deploy
1. Inspect migration state cleanly from a staging/local shell (with read-only verification first):
   ```bash
   cd services/api
   alembic current
   alembic history --verbose
   ```
2. If a newly deployed revision partially failed inside a transaction (PostgreSQL transactional DDL rolls back failed statements cleanly), verify table state or step back to prior revision (`alembic downgrade -1`) **only** when zero protected `users`/`github_credentials` data would be dropped (migrations `0003+` explicitly guard against accidental credential/user table destruction).

### 2. Point-in-Time / Branch Restore (Neon Free)
1. Neon Free keeps recent branch history (within Neon free tier window). Never run destructive `DROP` commands on production `main` branch.
2. Create a Neon recovery branch from the pre-incident timestamp in the Neon Console.
3. Point a **staging** API instance at the recovery branch `DATABASE_URL` and verify:
   - `alembic upgrade head` completes cleanly
   - `GET /ready` returns `200`
   - Spot-check row counts (`users`, `saved_opportunities`, `contribution_tasks`, `task_approvals`, `pull_requests`, `sandbox_usage_ledger`).
4. Once verified, swap `DATABASE_URL` in Render only after explicit owner confirmation.
