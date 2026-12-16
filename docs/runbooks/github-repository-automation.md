# GitHub Repository Automation Setup

## Configure webhook delivery

1. Set `GITHUB_WEBHOOK_SECRET` on the API service to a high-entropy secret from the
   deployment secret manager. Never commit the value.
2. Configure a GitHub webhook for
   `https://YOUR_API_HOST/api/v1/webhooks/github`.
3. Select JSON payloads and configure the same secret.
4. Subscribe to `workflow_run` and `issues` events. Deliveries are verified using
   `X-Hub-Signature-256` and deduplicated by `X-GitHub-Delivery`.
5. Apply database migration `0028` before enabling repository policies.

## Configure repository policy

Use the signed-in dashboard session and CSRF token:

- `GET /api/v1/automation/repositories`
- `PUT /api/v1/automation/repositories/{owner}/{repo}`
- `DELETE /api/v1/automation/repositories/{owner}/{repo}`

The API verifies that the connected GitHub identity can access the repository,
including organization repositories. CI failure automation and issue automation
are disabled by default.

Example request:

```json
{
  "ci_failure_enabled": true,
  "issue_automation_enabled": true,
  "auto_merge_enabled": false,
  "require_human_review": true,
  "required_checks": ["api", "web"]
}
```

## Event behavior

- A completed failed `workflow_run` on the configured default branch queues a
  repository-targeted CI health scan. The repository policy must be enabled.
- An opened/reopened issue queues the existing issue qualification pipeline only
  when issue automation is enabled. The issue is re-fetched and qualified before
  a contribution task is created.
- Pull requests are not treated as issues. Questions, duplicates and issues labelled
  security/vulnerability/CVE/support are held for manual triage.
- Webhook ingress does not run code or call a model. It only persists a minimal
  receipt and enqueues durable PostgreSQL jobs.

## Current boundaries

The current workspace authentication stores one GitHub OAuth identity per workspace
user. This initial policy layer can target personal and organization repositories
visible to that identity, but it does not yet manage multiple separately connected
GitHub accounts or GitHub App installations. The webhook records installation IDs
for the next account/installation registry slice.

Automatic merge is opt-in at the policy schema but remains inert until the merge
executor enforces required checks, approval, no-draft/no-conflict, unchanged head SHA,
security validation and post-merge default-branch CI. Branch protection must never
be bypassed. Human review remains required by default.

The provider-neutral contract is in `services/api/app/repository_provider.py`.
GitHub is the first adapter. The existing durable PostgreSQL worker, bounded agent
DAG and isolated sandbox remain the execution substrate; this slice does not replace
them with another queue or orchestration service.
