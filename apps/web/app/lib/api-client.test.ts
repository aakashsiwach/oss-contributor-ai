import assert from "node:assert/strict";
import test from "node:test";
import {
  ApiClientError,
  createApiClient,
  CSRF_HEADER_NAME,
  CSRF_HEADER_VALUE,
  resolveApiBaseUrl,
} from "./api-client";
import { formatAuthError } from "./auth";

test("resolveApiBaseUrl normalizes configured URLs and avoids trailing slashes", () => {
  assert.equal(resolveApiBaseUrl("http://127.0.0.1:8000///"), "http://127.0.0.1:8000");
  assert.equal(resolveApiBaseUrl("  https://api.example.com/  "), "https://api.example.com");
});

test("API client searches repositories and issues and surfaces 429 rate-limit metadata", async () => {
  const calls: { url: string; method?: string }[] = [];
  const client = createApiClient({
    baseUrl: "http://localhost:8000/",
    fetchImpl: async (input, init) => {
      calls.push({ url: String(input), method: init?.method });
      if (String(input).includes("/repositories")) {
        return new Response(
          JSON.stringify({
            total_count: 1,
            page: 1,
            per_page: 10,
            incomplete_results: false,
            items: [
              {
                id: 101,
                full_name: "tiangolo/fastapi",
                description: "FastAPI",
                html_url: "https://github.com/tiangolo/fastapi",
                language: "Python",
                stargazers_count: 80000,
                open_issues_count: 42,
                updated_at: "2026-12-01T10:00:00Z",
              },
            ],
          }),
          { status: 200 },
        );
      }

      return new Response(
        JSON.stringify({ detail: "GitHub API rate limit exceeded. Retry after 30 seconds." }),
        { status: 429, headers: { "Retry-After": "30" } },
      );
    },
  });

  const repos = await client.searchRepositories({
    query: "fastapi",
    page: 1,
    perPage: 10,
    sort: "stars",
    order: "desc",
  });
  assert.equal(repos.items.length, 1);
  assert.equal(
    calls[0].url,
    "http://localhost:8000/api/v1/github/repositories?q=fastapi&per_page=10&page=1&sort=stars&order=desc",
  );

  await assert.rejects(
    () =>
      client.searchIssues({
        query: "good first issue",
        page: 1,
        perPage: 10,
        sort: "updated",
        order: "desc",
      }),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.status, 429);
      assert.equal(err.isRateLimit, true);
      assert.equal(err.retryAfterSeconds, 30);
      return true;
    },
  );
});

test("API client integrates the backend saved-opportunity list, create, duplicate, and delete contract", async () => {
  const requests: { url: string; method: string; body?: string }[] = [];
  let createCount = 0;
  const savedRecord = {
    id: "3f1c2d9e-7c1b-4d3a-9a51-0e6c2f1b8a77",
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    repository_full_name: "example/repo",
    issue_number: 12,
    description: null,
    language: null,
    labels: ["good first issue"],
    state: "open",
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
  };

  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      requests.push({
        url,
        method,
        body: typeof init?.body === "string" ? init.body : undefined,
      });

      if (method === "GET" && url.includes("/api/v1/opportunities")) {
        return new Response(
          JSON.stringify({
            total_count: 1,
            page: 1,
            per_page: 100,
            items: [savedRecord],
          }),
          { status: 200 },
        );
      }

      if (method === "POST" && url.endsWith("/api/v1/opportunities")) {
        createCount += 1;
        if (createCount === 1) {
          return new Response(JSON.stringify(savedRecord), { status: 201 });
        }
        return new Response(
          JSON.stringify({
            detail: "This GitHub object is already saved.",
            existing_id: savedRecord.id,
          }),
          { status: 409 },
        );
      }

      if (method === "DELETE" && url.endsWith(`/api/v1/opportunities/${savedRecord.id}`)) {
        return new Response(null, { status: 204 });
      }

      return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    },
  });

  const listed = await client.listOpportunities();
  assert.equal(
    requests[0].url,
    "http://localhost:8000/api/v1/opportunities?page=1&per_page=100",
  );
  assert.equal(listed.items.length, 1);
  assert.equal(listed.items[0].id, savedRecord.id);
  assert.equal(listed.items[0].html_url, savedRecord.github_url);
  assert.equal(listed.items[0].saved_at, savedRecord.created_at);

  const created = await client.createOpportunity({
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    labels: ["good first issue"],
    state: "open",
  });
  assert.equal(created.id, savedRecord.id);

  assert.deepEqual(JSON.parse(requests[1].body ?? "{}"), {
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    labels: ["good first issue"],
    state: "open",
  });

  await assert.rejects(
    () =>
      client.createOpportunity({
        opportunity_type: "issue",
        github_id: 5001,
        github_url: "https://github.com/example/repo/issues/12",
        title: "Improve API error handling",
        labels: ["good first issue"],
        state: "open",
      }),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.status, 409);
      assert.equal(err.isConflict, true);
      assert.equal(err.existingId, savedRecord.id);
      return true;
    },
  );

  await client.deleteOpportunity(savedRecord.id);
  assert.equal(requests[3].method, "DELETE");
  assert.equal(
    requests[3].url,
    `http://localhost:8000/api/v1/opportunities/${savedRecord.id}`,
  );
});

test("API client surfaces missing backend endpoints honestly without fake success", async () => {
  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () => new Response(null, { status: 404 }),
  });

  await assert.rejects(
    () => client.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNotFound, true);
      assert.equal(err.status, 404);
      return true;
    },
  );
});

test("API client translates network failures and 503 service unavailable errors clearly", async () => {
  const networkClient = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () => {
      throw new TypeError("Failed to fetch");
    },
  });

  await assert.rejects(
    () => networkClient.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNetworkError, true);
      assert.match(err.message, /Network error while contacting the API/);
      return true;
    },
  );

  const dbDownClient = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () =>
      new Response(
        JSON.stringify({ detail: "Database is temporarily unavailable. Please try again." }),
        { status: 503 },
      ),
  });

  await assert.rejects(
    () => dbDownClient.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isServiceUnavailable, true);
      assert.equal(err.status, 503);
      assert.match(err.message, /Discovery search remains available/);
      return true;
    },
  );
});

test("API client integrates qualification and repository context inspection endpoints", async () => {
  const calls: { url: string; method: string }[] = [];
  const sampleContext = {
    id: "ctx-1",
    opportunity_id: null,
    repository_full_name: "tiangolo/fastapi",
    github_url: "https://github.com/tiangolo/fastapi",
    ref_requested: null,
    commit_sha: "abc123def456",
    status: "ready",
    trust_warning: "Untrusted repository content.",
    osv_status: "checked",
    detected_stack: {
      languages: ["Python"],
      frameworks: ["fastapi"],
      package_managers: ["pip"],
      test_commands: ["pytest"],
      lint_commands: [],
      ci_workflows: [],
    },
    repo_map: {
      default_branch: "main",
      total_files: 10,
      truncated: false,
      directories: [],
      entrypoints: [],
      manifests: ["pyproject.toml"],
    },
    project_docs: [],
    dependencies: [],
    vulnerabilities: [],
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
  };

  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      calls.push({ url, method });

      if (url.includes("/api/v1/github/qualify")) {
        return new Response(
          JSON.stringify({
            github_url: "https://github.com/tiangolo/fastapi",
            target_type: "repository",
            repository_full_name: "tiangolo/fastapi",
            issue_number: null,
            readiness_tier: "ready",
            score: 100,
            signals: [],
            competing_prs: [],
            warnings: [],
            checked_at: "2026-12-02T00:00:00Z",
          }),
          { status: 200 },
        );
      }

      if (method === "POST" && url.endsWith("/api/v1/contexts")) {
        return new Response(JSON.stringify(sampleContext), { status: 201 });
      }
      if (method === "GET" && url.includes("/api/v1/contexts?")) {
        return new Response(
          JSON.stringify({ total_count: 1, page: 1, per_page: 20, items: [sampleContext] }),
          { status: 200 },
        );
      }
      if (method === "DELETE" && url.endsWith("/api/v1/contexts/ctx-1")) {
        return new Response(null, { status: 204 });
      }
      return new Response(null, { status: 404 });
    },
  });

  const qualified = await client.qualifyTarget("https://github.com/tiangolo/fastapi");
  assert.equal(qualified.readiness_tier, "ready");
  assert.equal(
    calls[0].url,
    "http://localhost:8000/api/v1/github/qualify?github_url=https%3A%2F%2Fgithub.com%2Ftiangolo%2Ffastapi",
  );

  const inspected = await client.inspectRepository({
    github_url: "https://github.com/tiangolo/fastapi",
  });
  assert.equal(inspected.commit_sha, "abc123def456");

  const listed = await client.listContexts({ repository_full_name: "tiangolo/fastapi" });
  assert.equal(listed.items.length, 1);

  await client.deleteContext("ctx-1");
  assert.equal(calls[3].method, "DELETE");
});

test("API client handles C-AUTH-1 config, session, CSRF header, credentials, 401/403, and logout", async () => {
  const recorded: {
    url: string;
    method: string;
    credentials?: RequestCredentials;
    csrf?: string | null;
  }[] = [];

  let meStatus = 200;
  let logoutStatus = 204;

  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input, init) => {
      const headers = new Headers(init?.headers);
      recorded.push({
        url: String(input),
        method: init?.method ?? "GET",
        credentials: init?.credentials,
        csrf: headers.get(CSRF_HEADER_NAME),
      });
      const url = String(input);
      if (url.endsWith("/api/v1/auth/config")) {
        return new Response(JSON.stringify({ enabled: true, required: true }), { status: 200 });
      }
      if (url.endsWith("/api/v1/auth/me")) {
        if (meStatus === 401) {
          return new Response(JSON.stringify({ detail: "Authentication required." }), {
            status: 401,
          });
        }
        return new Response(
          JSON.stringify({
            id: "user-1",
            github_login: "octocat",
            avatar_url: "https://avatars.githubusercontent.com/u/1",
          }),
          { status: 200 },
        );
      }
      if (url.endsWith("/api/v1/auth/logout")) {
        if (logoutStatus === 403) {
          return new Response(
            JSON.stringify({ detail: "Missing or invalid CSRF protection header." }),
            { status: 403 },
          );
        }
        return new Response(null, { status: 204 });
      }
      if (url.includes("/api/v1/opportunities")) {
        return new Response(JSON.stringify({ detail: "Authentication required." }), {
          status: 401,
        });
      }
      return new Response(null, { status: 404 });
    },
  });

  assert.equal(
    client.getGitHubLoginUrl(),
    "http://localhost:8000/api/v1/auth/github/login",
  );

  const config = await client.getAuthConfig();
  assert.deepEqual(config, { enabled: true, required: true });
  assert.equal(recorded[0].credentials, "include");
  assert.equal(recorded[0].csrf, null);

  const user = await client.getCurrentUser();
  assert.deepEqual(user, {
    id: "user-1",
    github_login: "octocat",
    avatar_url: "https://avatars.githubusercontent.com/u/1",
    access_status: "approved",
    is_admin: false,
    github_write_authorized: false,
  });

  meStatus = 401;
  assert.equal(await client.getCurrentUser(), null);

  // Legacy API (no /auth/session -> 404) falls back to /auth/me.
  assert.ok(recorded.some((entry) => entry.url.endsWith("/api/v1/auth/session")));

  await client.logout();
  const logoutCall = recorded[recorded.length - 1];
  assert.equal(logoutCall.method, "POST");
  assert.equal(logoutCall.credentials, "include");
  assert.equal(logoutCall.csrf, CSRF_HEADER_VALUE);

  logoutStatus = 403;
  await assert.rejects(
    () => client.logout(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isForbidden, true);
      return true;
    },
  );

  await assert.rejects(
    () => client.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isUnauthorized, true);
      return true;
    },
  );

  assert.match(formatAuthError("invalid_state") ?? "", /expired/i);
  assert.equal(formatAuthError(null), null);
});

test("API client creates, lists, plans, and cancels Stage 4 bounded tasks", async () => {
  const sampleTask = {
    id: "task-1",
    opportunity_id: null,
    context_id: "ctx-1",
    repository_full_name: "example/repo",
    issue_number: 12,
    github_url: "https://github.com/example/repo/issues/12",
    pinned_commit_sha: "abc123def456",
    title: "Fix blank query bug",
    task_description: "",
    state: "awaiting_execution",
    execution_plan: null,
    scope_controls: {
      single_issue_only: true,
      pinned_commit_sha: "abc123def456",
      allowed_paths: ["src/index.ts"],
      prohibited_actions: ["github_write_without_approval"],
      competing_pr_checked: false,
      required_validation_checks: [],
    },
    agent_provider: null,
    agent_model: null,
    run_id: null,
    budget: {
      max_tokens: 40000,
      max_wall_seconds: 600,
      max_retries: 2,
      max_cost_usd: 2.0,
      used_tokens: 0,
      used_seconds: 0,
      used_cost_usd: 0.0,
    },
    retry_count: 0,
    error_detail: null,
    started_at: null,
    ended_at: null,
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    audit_events: [],
  };

  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url.endsWith("/api/v1/tasks")) {
        return new Response(JSON.stringify({ ...sampleTask, state: "created" }), { status: 201 });
      }
      if (method === "GET" && url.includes("/api/v1/tasks?")) {
        return new Response(
          JSON.stringify({ total_count: 1, page: 1, per_page: 20, items: [sampleTask] }),
          { status: 200 },
        );
      }
      if (method === "POST" && url.endsWith("/api/v1/tasks/task-1/plan")) {
        return new Response(JSON.stringify(sampleTask), { status: 200 });
      }
      if (method === "POST" && url.endsWith("/api/v1/tasks/task-1/execute")) {
        return new Response(
          JSON.stringify({
            ...sampleTask,
            state: "validating",
            patch_metadata: {
              diff_text: "--- a/src/index.ts\n+++ b/src/index.ts\n+return q;\n",
              patch_sha256: "abc123",
              changed_files: ["src/index.ts"],
              added_lines: 1,
              deleted_lines: 0,
            },
          }),
          { status: 200 },
        );
      }
      if (method === "POST" && url.endsWith("/api/v1/tasks/task-1/validate")) {
        return new Response(
          JSON.stringify({
            ...sampleTask,
            state: "awaiting_review",
            validation_results: {
              overall_status: "passed",
              patch_sha256: "abc123",
              checks: [],
              secret_findings: [],
              scope_findings: [],
              quality_warnings: [],
              blocking_issues: [],
              workspace_id: "ws-1",
              cleanup_verified: true,
              resource_usage: { cpu_ms: 100, peak_memory_mb: 64, disk_mb: 2, wall_seconds: 1 },
              validated_at: "2026-12-02T00:00:00Z",
            },
          }),
          { status: 200 },
        );
      }
      if (method === "POST" && url.endsWith("/api/v1/tasks/task-1/retry")) {
        return new Response(
          JSON.stringify({ ...sampleTask, state: "awaiting_execution", retry_count: 1 }),
          { status: 200 },
        );
      }
      if (method === "POST" && url.endsWith("/api/v1/tasks/task-1/cancel")) {
        return new Response(JSON.stringify({ ...sampleTask, state: "cancelled" }), { status: 200 });
      }
      return new Response(null, { status: 404 });
    },
  });

  const created = await client.createTask({ context_id: "ctx-1", title: "Fix blank query bug" });
  assert.equal(created.state, "created");
  const listed = await client.listTasks();
  assert.equal(listed.items.length, 1);
  const planned = await client.planTask("task-1", {});
  assert.equal(planned.state, "awaiting_execution");
  const executed = await client.executeTask("task-1", "mini-swe-agent");
  assert.equal(executed.state, "validating");
  assert.equal(executed.patch_metadata?.patch_sha256, "abc123");
  const validated = await client.validateTask("task-1");
  assert.equal(validated.state, "awaiting_review");
  assert.equal(validated.validation_results?.overall_status, "passed");
  const retried = await client.retryTask("task-1");
  assert.equal(retried.retry_count, 1);
  assert.equal(retried.state, "awaiting_execution");
  const cancelled = await client.cancelTask("task-1");
  assert.equal(cancelled.state, "cancelled");
});

test("API client covers Stage 6 approval, Stage 7 draft PR/sync, Stage 8 prefs/jobs, and Stage 9 metrics/delete", async () => {
  const sampleTaskBase = {
    id: "task-1",
    opportunity_id: null,
    context_id: "ctx-1",
    repository_full_name: "example/demo",
    issue_number: 42,
    github_url: "https://github.com/example/demo/issues/42",
    pinned_commit_sha: "abc123def456",
    title: "Fix bug",
    task_description: "",
    state: "approved",
    execution_plan: null,
    scope_controls: {
      single_issue_only: true,
      pinned_commit_sha: "abc123def456",
      allowed_paths: [],
      prohibited_actions: [],
      competing_pr_checked: true,
      required_validation_checks: [],
    },
    agent_provider: null,
    agent_model: null,
    run_id: null,
    budget: {
      max_tokens: 40000,
      max_wall_seconds: 600,
      max_retries: 2,
      max_cost_usd: 2.0,
      used_tokens: 0,
      used_seconds: 0,
      used_cost_usd: 0,
    },
    retry_count: 0,
    patch_metadata: null,
    validation_results: null,
    error_detail: null,
    started_at: null,
    ended_at: null,
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    audit_events: [],
    approvals: [],
    pull_request: null,
  };
  const samplePr = {
    id: "pr-1",
    task_id: "task-1",
    approval_id: "ap-1",
    repository_full_name: "example/demo",
    fork_full_name: "octocat/demo",
    branch_name: "oss-ai/task-1",
    pr_number: 99,
    pr_url: "https://github.com/example/demo/pull/99",
    title: "Fix bug",
    body: "Body",
    patch_sha256: "a".repeat(64),
    draft: true,
    pr_state: "open",
    ci_status: "success",
    maintainer_outcome: "pending",
    last_synced_at: "2026-12-02T00:00:00Z",
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
  };
  const samplePref = {
    id: "pref-1",
    preferred_languages: ["TypeScript"],
    preferred_topics: ["cli"],
    excluded_repositories: [],
    daily_task_limit: 5,
    default_max_tokens: 40000,
    default_max_wall_seconds: 600,
    schedule_enabled: true,
    autonomous_workflow_enabled: true,
    schedule_cron: "0 9 * * *",
    ci_monitor_enabled: false,
    ci_repair_enabled: false,
    ci_monitor_cron: "30 17 * * *",
    retention_days: 90,
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
  };
  const sampleJob = {
    id: "job-1",
    job_type: "scheduled_discovery",
    idempotency_key: null,
    status: "succeeded",
    payload: {},
    result: { matched_count: 1 },
    error_detail: null,
    attempts: 1,
    max_attempts: 3,
    cancel_requested: false,
    run_after: "2026-12-02T00:00:00Z",
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    completed_at: "2026-12-02T00:00:00Z",
  };

  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      if (method === "POST" && url.endsWith("/approve")) {
        return new Response(JSON.stringify(sampleTaskBase), { status: 200 });
      }
      if (method === "POST" && url.endsWith("/pull-request")) {
        return new Response(JSON.stringify(samplePr), { status: 201 });
      }
      if (method === "POST" && url.endsWith("/sync")) {
        return new Response(JSON.stringify({ ...samplePr, pr_state: "merged" }), { status: 200 });
      }
      if ((method === "GET" || method === "PUT") && url.endsWith("/api/v1/preferences")) {
        return new Response(JSON.stringify(samplePref), { status: 200 });
      }
      if (method === "POST" && url.endsWith("/api/v1/jobs/activate")) {
        return new Response(JSON.stringify({ ...sampleJob, job_type: "autonomous_discovery" }), { status: 202 });
      }
      if (method === "POST" && url.endsWith("/api/v1/jobs")) {
        return new Response(JSON.stringify(sampleJob), { status: 201 });
      }
      if (method === "POST" && url.endsWith("/api/v1/jobs/run-next")) {
        return new Response(JSON.stringify(sampleJob), { status: 200 });
      }
      if (method === "GET" && url.endsWith("/api/v1/metrics")) {
        return new Response(
          JSON.stringify({
            total_tasks: 1,
            completed_tasks: 1,
            failed_tasks: 0,
            validation_passed_tasks: 1,
            total_pull_requests: 1,
            merged_pull_requests: 1,
            closed_pull_requests: 0,
            total_tokens_used: 100,
            total_wall_seconds: 2,
            total_cost_usd: 0.01,
          }),
          { status: 200 },
        );
      }
      if (method === "GET" && url.endsWith("/api/v1/sandbox/quota")) {
        return new Response(
          JSON.stringify({
            period_month: "2026-12",
            provider: "vercel",
            configured: true,
            used_cpu_ms: 500,
            monthly_cpu_limit_ms: 14400000,
            remaining_cpu_ms: 14399500,
            total_runs_this_month: 1,
            monthly_run_limit: 150,
            user_runs_this_month: 1,
            per_user_monthly_run_limit: 30,
            active_sandboxes: 0,
            max_concurrent_sandboxes: 2,
            soft_warning: false,
            circuit_breaker_tripped: false,
            circuit_breaker_reason: null,
            accounting_note: "Advisory ledger.",
          }),
          { status: 200 },
        );
      }
      if (method === "GET" && url.endsWith("/api/v1/ai/providers/status")) {
        return new Response(JSON.stringify({ execution_mode: "AI_MODE", enabled: true }), { status: 200 });
      }
      if (method === "GET" && url.endsWith("/ready")) {
        return new Response(
          JSON.stringify({
            status: "ready",
            service: "oss-contributor-api",
            database: { status: "ok" },
            sandbox: { status: "ok" },
            auth: { status: "unconfigured" },
            sandbox_provider: "vercel",
            sandbox_configured: true,
            free_tier_mode: true,
          }),
          { status: 200 },
        );
      }
      if (method === "DELETE" && url.endsWith("/api/v1/tasks/task-1")) {
        return new Response(null, { status: 204 });
      }
      return new Response(null, { status: 404 });
    },
  });

  const approved = await client.approveTask("task-1", { patch_sha256: "a".repeat(64) });
  assert.equal(approved.state, "approved");
  const pr = await client.createPullRequest("task-1", { title: "Fix bug" });
  assert.equal(pr.pr_number, 99);
  const synced = await client.syncPullRequest("pr-1");
  assert.equal(synced.pr_state, "merged");
  const pref = await client.updatePreferences({
    preferred_languages: ["TypeScript"],
    preferred_topics: ["cli"],
    excluded_repositories: [],
    daily_task_limit: 5,
    default_max_tokens: 40000,
    default_max_wall_seconds: 600,
    schedule_enabled: false,
    autonomous_workflow_enabled: false,
    schedule_cron: "0 9 * * *",
    ci_monitor_enabled: false,
    ci_repair_enabled: false,
    ci_monitor_cron: "30 17 * * *",
    retention_days: 90,
  });
  assert.equal(pref.daily_task_limit, 5);
  const activated = await client.activateAutonomousWorkflow();
  assert.equal(activated.job_type, "autonomous_discovery");
  const job = await client.enqueueJob({ job_type: "scheduled_discovery" });
  assert.equal(job.job_type, "scheduled_discovery");
  const ran = await client.runNextJob();
  assert.equal(ran?.status, "succeeded");
  const metrics = await client.getMetrics();
  assert.equal(metrics.merged_pull_requests, 1);
  const quota = await client.getSandboxQuota();
  assert.equal(quota.provider, "vercel");
  assert.equal(quota.used_cpu_ms, 500);
  const aiStatus = await client.getAIExecutionStatus();
  assert.equal(aiStatus.execution_mode, "AI_MODE");
  assert.equal(aiStatus.enabled, true);
  const ready = await client.getReadiness();
  assert.equal(ready.status, "ready");
  assert.equal(ready.free_tier_mode, true);
  await client.deleteTask("task-1");
});


test("current user is read from /auth/session without a 401 when signed out", async () => {
  const urls: string[] = [];
  let session: unknown = { authenticated: false, user: null };
  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input) => {
      urls.push(String(input));
      if (String(input).endsWith("/api/v1/auth/session")) {
        return new Response(JSON.stringify(session), { status: 200 });
      }
      return new Response(null, { status: 500 });
    },
  });

  assert.equal(await client.getCurrentUser(), null);
  session = {
    authenticated: true,
    user: { id: "u-1", github_login: "octocat", avatar_url: null, access_status: "pending", is_admin: true, github_write_authorized: true },
  };
  assert.deepEqual(await client.getCurrentUser(), {
    id: "u-1",
    github_login: "octocat",
    avatar_url: null,
    access_status: "pending",
    is_admin: true,
    github_write_authorized: true,
  });
  // Never fell back to /auth/me.
  assert.ok(urls.every((url) => url.endsWith("/api/v1/auth/session")));
});



test("readiness client preserves structured diagnostics from HTTP 503", async () => {
  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () =>
      new Response(
        JSON.stringify({
          status: "not_ready",
          service: "oss-contributor-api",
          database: {
            status: "error",
            code: "DATABASE_UNREACHABLE",
            detail: "Database health check failed (OperationalError).",
          },
          sandbox: {
            status: "error",
            code: "SANDBOX_AUTH_REJECTED",
            detail: "Sandbox runner rejected its configured token.",
          },
          auth: { status: "ok" },
          redis: { status: "unconfigured" },
          ai_provider: { status: "unconfigured", code: "AI_PROVIDER_USER_SCOPED" },
          webhooks: { status: "ok" },
          sandbox_provider: "vercel",
          sandbox_configured: false,
          free_tier_mode: true,
        }),
        { status: 503, headers: { "Content-Type": "application/json" } },
      ),
  });

  const readiness = await client.getReadiness();
  assert.equal(readiness.status, "not_ready");
  assert.equal(readiness.database.code, "DATABASE_UNREACHABLE");
  assert.equal(readiness.sandbox.code, "SANDBOX_AUTH_REJECTED");
});


test("AI execution status reports FREE_MODE and rejects malformed responses", async () => {
  const freeClient = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input) => {
      assert.ok(String(input).endsWith("/api/v1/ai/providers/status"));
      return new Response(JSON.stringify({ execution_mode: "FREE_MODE", enabled: false }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
  });

  assert.deepEqual(await freeClient.getAIExecutionStatus(), {
    execution_mode: "FREE_MODE",
    enabled: false,
  });

  const malformedClient = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () => new Response(
      JSON.stringify({ execution_mode: "UNKNOWN", enabled: true }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  });
  await assert.rejects(
    () => malformedClient.getAIExecutionStatus(),
    (error: unknown) => error instanceof ApiClientError && /unexpected AI execution status/.test(error.message),
  );
});
