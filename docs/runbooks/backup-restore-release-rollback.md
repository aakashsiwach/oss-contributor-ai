# Backup, Restore, Release and Rollback Drill

This runbook is an operator procedure, not evidence that a drill has been executed.
Record timestamps, operator, environment, backup identifiers, verification output and
the resulting release/rollback commit in the deployment evidence store. Never place
database URLs, tokens, dumps, or customer data in a pull request.

## Safety rules

- Use a non-production restore target for the first drill. A production restore requires
  an approved incident/change record and an explicit maintenance window.
- Confirm the backup belongs to the correct environment and is encrypted at rest and
  in transit. Restrict access to the smallest operator group.
- Do not overwrite the only known-good backup. Keep at least one separately retained
  recovery point before destructive database or schema operations.
- Do not run migrations backwards as a substitute for restoring data unless the
  migration has an explicitly reviewed downgrade path.
- Keep GitHub auto-merge disabled for contribution workflows. Release promotion is
  a separate operator-controlled action.

## 1. Capture a recovery point

1. Record the current production API and web deployment IDs, Git commit SHA, migration
   head (alembic current), and UTC timestamp.
2. Use the database provider's supported backup/PITR facility. For PostgreSQL, an
   operator with approved network access may also create a logical backup:

       pg_dump --format=custom --no-owner --no-acl --file=oss-contributor-pre-release.dump "$DATABASE_URL"
       pg_restore --list oss-contributor-pre-release.dump > backup-contents.txt

3. Store the dump in the approved encrypted backup location. Do not commit it or upload
   it to GitHub artifacts.
4. Record the provider backup/PITR identifier, retention expiry, encryption status,
   dump size, and SHA-256 digest:

       sha256sum oss-contributor-pre-release.dump

5. Verify that the backup can be read (pg_restore --list) and that the required
   encryption/key recovery path is available to the on-call operator.

## 2. Restore drill (isolated target)

1. Provision an empty, isolated PostgreSQL database using the same supported major
   version as the source. Do not point the restore command at production.
2. Restore with a dedicated least-privilege restore identity:

       pg_restore --clean --if-exists --no-owner --no-acl --dbname="$RESTORE_DATABASE_URL" oss-contributor-pre-release.dump

3. Run the repository migration check against the restored target and verify the
   expected Alembic head. If the application expects migrations to be applied after
   restore, review the migration plan before running alembic upgrade head.
4. Start an isolated API instance against the restored database. Verify:
   - /health and /ready return healthy database status;
   - user/workspace counts and representative task/workflow records match the
     pre-backup inventory (use aggregate counts, not personal data in the report);
   - token hashes remain hashes and no plaintext credentials appear in the database;
   - queue/lease recovery does not duplicate a GitHub write or submit a PR;
   - a read-only MCP request works with a drill-only account/token.
5. Destroy the isolated restore database and temporary credentials after recording
   the result. Preserve the evidence report, not the restored customer data.

## 3. Release drill

1. Confirm the target commit is on the protected main branch and its required CI jobs
   passed (API SQLite, API PostgreSQL, web, E2E, dependency/security gates).
2. Capture current Vercel and Render deployment identifiers and the database migration
   head. Confirm the recovery point from section 1 is available.
3. Review migration compatibility: expand/contract changes, nullable/default behavior,
   indexes/locks, and whether the previous application version can run against the
   post-migration schema.
4. Deploy to preview/staging first. Run the live verifier:

       python scripts/verify_live_deployment.py
       python scripts/verify_live_mcp.py --verify-mcp

   The MCP command requires MCP_ACCESS_TOKEN; do not paste it into a shell transcript.
   To verify GitHub OAuth write authorization, set GITHUB_OAUTH_VERIFY_TOKEN and run
   python scripts/verify_live_mcp.py --verify-github-scope.
5. Promote using the deployment provider's normal controlled promotion workflow.
   Verify /health, /ready, authenticated API boundaries, OAuth discovery, MCP
   initialize/tools/list, sandbox lifecycle (when enabled), and queue processing.
6. Record deployment IDs, commit SHA, migration head, verification output and operator.

## 4. Rollback drill

1. Use staging or a dedicated drill environment. Select a previously known-good
   deployment ID and confirm it is compatible with the current database schema.
2. Roll back the web and API deployments using the provider's deployment rollback or
   redeploy-previous-version mechanism. Do not guess a deployment identifier.
3. Re-run health/readiness, authentication, MCP discovery, and a read-only workflow
   inspection. Confirm workers resume without duplicate job execution.
4. If a schema change is not backward-compatible, application rollback alone is
   unsafe. Follow the approved database recovery plan: forward-fix where possible;
   otherwise restore to a new database from the selected backup/PITR point, validate
   it, and switch traffic only under the incident/change approval.
5. Confirm queue leases, scheduled jobs, sandbox workspaces, and external GitHub
   submission attempts reconcile safely. Never retry a possibly completed remote PR
   creation until the idempotency/reconciliation check has run.
6. Record rollback duration, data-loss window (RPO), recovery duration (RTO), failures,
   and follow-up actions.

## 5. Evidence record

| Field | Required evidence |
|---|---|
| Drill ID / date | Unique ID and UTC start/end |
| Environment | Isolated restore, staging, or approved production window |
| Source | Backup/PITR ID, DB major version, source commit and Alembic head |
| Restore | Target identifier, restore command/version, validation result |
| Release | Commit SHA, CI run URL, deployment IDs |
| Rollback | Previous deployment IDs, schema compatibility decision |
| Recovery | Measured RPO/RTO, readiness and MCP results |
| Outcome | Pass/fail, operator, incident/change reference, remediation owner |

A runbook walkthrough or successful CI job is not a completed backup/restore drill.
Only a recorded restore from an actual backup and a recorded rollback of a real
deployment qualify as operational evidence.
