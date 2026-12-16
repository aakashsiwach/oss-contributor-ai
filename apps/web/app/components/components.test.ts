import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import AgentProfilesPanel from "./agent-profiles-panel";
import EngineeringInsights from "./engineering-insights";
import SetupChecklist, { FOCUS_REFRESH_COOLDOWN_MS, hasReadyAgent, isProviderReady, shouldRefreshOnFocus } from "./setup-checklist";
import GitHubConnectionStatus from "./github-connection-status";
import OpportunityCard from "./opportunity-card";
import SavedOpportunitiesPanel from "./saved-opportunities-panel";
import ContextWorkspace from "./context-workspace";
import OperationsPanel from "./operations-panel";
import TaskWorkspace from "./task-workspace";
import ActivityCenter from "./activity-center";
import { MCPConnectionPanel } from "./mcp-connection-panel";
import ToastRegion from "./toast-region";
import { RepositoryAccessNotice } from "./connected-github-repositories";
import DiscoveryDashboard from "../discovery-dashboard";
import { formatAuthError } from "../lib/auth";
import type { RepoContextBundle } from "../lib/intelligence";
import type { SavedOpportunity } from "../lib/opportunities";
import type { TaskDetail, WorkflowDetail } from "../lib/tasks";

const SAMPLE_SAVED_ITEMS: SavedOpportunity[] = [
  {
    id: "opp-issue-1",
    opportunity_type: "issue",
    github_id: 5001,
    title: "Improve API error handling",
    repository_full_name: "example/repo",
    html_url: "https://github.com/example/repo/issues/12",
    description: null,
    language: null,
    stargazers_count: null,
    issue_number: 12,
    labels: ["good first issue", "help wanted"],
    comments: 3,
    updated_at: "2026-12-01T09:00:00Z",
    saved_at: "2026-12-01T10:00:00Z",
  },
  {
    id: "opp-repo-2",
    opportunity_type: "repository",
    github_id: 101,
    title: "tiangolo/fastapi",
    repository_full_name: "tiangolo/fastapi",
    html_url: "https://github.com/tiangolo/fastapi",
    description: "FastAPI framework",
    language: "Python",
    stargazers_count: 80000,
    issue_number: null,
    labels: [],
    comments: null,
    updated_at: "2026-12-01T10:00:00Z",
    saved_at: "2026-12-01T11:00:00Z",
  },
];

test("OpportunityCard renders save, checking lock, pending spinner, and inline delete confirmation", () => {
  const unsavedHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "repository",
      title: "tiangolo/fastapi",
      htmlUrl: "https://github.com/tiangolo/fastapi",
      description: "FastAPI framework",
      badgeText: "Python",
      stars: 80000,
      openIssuesCount: 42,
      updatedAt: "2026-12-01T10:00:00Z",
      isSaved: false,
      isPending: false,
      onSave: () => {},
    }),
  );

  assert.match(unsavedHtml, /Repository/);
  assert.match(unsavedHtml, /Save opportunity/);
  assert.match(unsavedHtml, /tiangolo\/fastapi/);

  const checkingHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "repository",
      title: "tiangolo/fastapi",
      htmlUrl: "https://github.com/tiangolo/fastapi",
      isSaved: false,
      isCheckingSaved: true,
      onSave: () => {},
    }),
  );
  assert.match(checkingHtml, /Checking…/);
  assert.match(checkingHtml, /disabled=""/);
  assert.match(checkingHtml, /spinner/);

  const savedPendingHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Improve API error handling",
      htmlUrl: "https://github.com/example/repo/issues/12",
      subtitle: "example/repo",
      badgeText: "#12",
      labels: ["good first issue"],
      isSaved: true,
      isPending: true,
      pendingLabel: "Removing…",
      onSave: () => {},
      onRemove: () => {},
    }),
  );

  assert.match(savedPendingHtml, /Issue/);
  assert.match(savedPendingHtml, /Saved/);
  assert.match(savedPendingHtml, /Removing…/);
  assert.match(savedPendingHtml, /disabled=""/);
  assert.match(savedPendingHtml, /aria-busy="true"/);
  assert.match(savedPendingHtml, /spinner/);

  const confirmingHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Improve API error handling",
      htmlUrl: "https://github.com/example/repo/issues/12",
      isSaved: true,
      isConfirmingRemove: true,
      onConfirmRemove: () => {},
      onCancelConfirmRemove: () => {},
    }),
  );
  assert.match(confirmingHtml, /Remove saved item\?/);
  assert.match(confirmingHtml, /Confirm remove/);
  assert.match(confirmingHtml, /Cancel/);
  assert.match(confirmingHtml, /Confirm removing Improve API error handling/);
});

test("SavedOpportunitiesPanel renders loading, refreshing, error, empty CTA, filtered empty, and pagination states", () => {
  const baseProps = {
    items: [] as SavedOpportunity[],
    loading: false,
    error: "",
    filter: "all" as const,
    pendingKeys: new Set<string>(),
    feedback: null,
    onFilterChange: () => {},
    onRefresh: () => {},
    onRemove: () => {},
    onDismissFeedback: () => {},
  };

  const loadingHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, { ...baseProps, loading: true }),
  );
  assert.match(loadingHtml, /Loading saved opportunities…/);
  assert.match(loadingHtml, /aria-busy="true"/);

  const refreshingPopulatedHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      items: SAMPLE_SAVED_ITEMS,
      loading: true,
    }),
  );
  assert.match(refreshingPopulatedHtml, /Syncing saved list…/);
  assert.match(refreshingPopulatedHtml, /Improve API error handling/);

  const errorHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      error: "Saved opportunities endpoint is unavailable on the API (404).",
    }),
  );
  assert.match(errorHtml, /role="alert"/);
  assert.match(errorHtml, /Retry loading/);
  assert.match(errorHtml, /404/);

  const emptyWithCtaHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      onBrowseStarter: () => {},
    }),
  );
  assert.match(emptyWithCtaHtml, /No saved opportunities yet/);
  assert.match(emptyWithCtaHtml, /Browse good first issues/);
  assert.match(emptyWithCtaHtml, /Explore repositories/);

  const filteredEmptyHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      items: [SAMPLE_SAVED_ITEMS[0]],
      filter: "repository",
    }),
  );
  assert.match(filteredEmptyHtml, /No saved repositories/);
  assert.match(filteredEmptyHtml, /Show all saved opportunities/);

  const paginatedHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      items: SAMPLE_SAVED_ITEMS,
      totalCount: 150,
      onLoadMore: () => {},
    }),
  );
  assert.match(paginatedHtml, /Saved opportunities \(150\)/);
  assert.match(paginatedHtml, /Showing 2 of 150 saved opportunities/);
  assert.match(paginatedHtml, /Load more saved/);
});

test("ToastRegion renders success status and retryable error alerts", () => {
  const html = renderToStaticMarkup(
    React.createElement(ToastRegion, {
      toasts: [
        {
          id: "t-1",
          kind: "success",
          message: 'Saved "tiangolo/fastapi" to your opportunities.',
        },
        {
          id: "t-2",
          kind: "error",
          message: "Network error while contacting the API.",
          actionLabel: "Retry",
          onAction: () => {},
        },
      ],
      onDismiss: () => {},
    }),
  );

  assert.match(html, /role="status"/);
  assert.match(html, /role="alert"/);
  assert.match(html, /Saved &quot;tiangolo\/fastapi&quot; to your opportunities\./);
  assert.match(html, /Network error while contacting the API\./);
  assert.match(html, /Retry/);
  assert.match(html, /Dismiss/);
});

test("DiscoveryDashboard and GitHubConnectionStatus render structured filters, saved panel, and auth readiness", () => {
  const dashboardHtml = renderToStaticMarkup(React.createElement(DiscoveryDashboard));
  assert.match(dashboardHtml, /Language/);
  assert.match(dashboardHtml, /Repository/);
  assert.match(dashboardHtml, /Good first issue/);
  assert.match(dashboardHtml, /Help wanted/);
  assert.match(dashboardHtml, /Unclaimed only/);
  assert.match(dashboardHtml, /Custom label/);
  assert.match(dashboardHtml, /Saved opportunities/);

  const defaultAuthHtml = renderToStaticMarkup(React.createElement(GitHubConnectionStatus));
  // Setup-required state stays compact: no in-flow popover pushing the brand down.
  assert.match(defaultAuthHtml, /Sign-in unavailable/);
  assert.doesNotMatch(defaultAuthHtml, /auth-popover/);

  const serviceErrorHtml = renderToStaticMarkup(
    React.createElement(GitHubConnectionStatus, {
      integration: { state: { status: "error", user: null, required: true, note: "503: Service Unavailable" } },
    }),
  );
  assert.match(serviceErrorHtml, /Service unavailable/);
  assert.match(serviceErrorHtml, /dot dot-warning/);
  assert.doesNotMatch(serviceErrorHtml, /setup/i);

  const gatedHtml = renderToStaticMarkup(
    React.createElement(GitHubConnectionStatus, {
      showSignIn: false,
      integration: {
        state: { status: "disconnected", user: null, required: true, note: "Sign in" },
        loginUrl: "http://localhost:8000/api/v1/auth/github/login",
      },
    }),
  );
  assert.doesNotMatch(gatedHtml, /Sign in with GitHub/);

  const disconnectedHtml = renderToStaticMarkup(
    React.createElement(GitHubConnectionStatus, {
      integration: {
        state: {
          status: "disconnected",
          user: null,
          required: true,
          note: "Sign in required",
        },
        loginUrl: "http://localhost:8000/api/v1/auth/github/login",
      },
    }),
  );
  assert.match(disconnectedHtml, /Sign-in required/);
  assert.match(disconnectedHtml, /href="http:\/\/localhost:8000\/api\/v1\/auth\/github\/login"/);
  assert.match(disconnectedHtml, /Sign in with GitHub/);

  const connectedAuthHtml = renderToStaticMarkup(
    React.createElement(GitHubConnectionStatus, {
      integration: {
        state: {
          status: "connected",
          user: { login: "octocat", avatarUrl: "https://avatars.githubusercontent.com/u/1" },
          note: "Connected",
        },
        onDisconnect: () => {},
      },
    }),
  );
  assert.match(connectedAuthHtml, /@octocat/);
  assert.match(connectedAuthHtml, /Sign out/);
  assert.match(connectedAuthHtml, /https:\/\/avatars\.githubusercontent\.com\/u\/1/);

  const errorDashboardHtml = renderToStaticMarkup(
    React.createElement(DiscoveryDashboard, {
      authErrorMessage: formatAuthError("access_denied"),
      loginUrl: "/api/v1/auth/github/login",
    }),
  );
  assert.match(errorDashboardHtml, /GitHub sign-in was cancelled/);
  assert.match(errorDashboardHtml, /href="\/api\/v1\/auth\/github\/login"/);
});

test("OpportunityCard qualification panel and ContextWorkspace render readiness, untrusted docs, and OSV caveats", () => {
  const qualifiedCardHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Fix query bug",
      htmlUrl: "https://github.com/example/repo/issues/12",
      qualification: {
        github_url: "https://github.com/example/repo/issues/12",
        target_type: "issue",
        repository_full_name: "example/repo",
        issue_number: 12,
        readiness_tier: "caution",
        score: 70,
        signals: [
          {
            id: "competing_prs",
            label: "Duplicate PR check",
            status: "warn",
            detail: "Found 1 open PR referencing #12.",
          },
        ],
        competing_prs: [
          {
            number: 45,
            title: "Draft fix",
            html_url: "https://github.com/example/repo/pull/45",
          },
        ],
        warnings: ["1 open PR already references #12."],
        checked_at: "2026-12-02T00:00:00Z",
      },
      onQualify: () => {},
      onInspect: () => {},
    }),
  );

  assert.match(qualifiedCardHtml, /CAUTION · 70\/100/);
  assert.match(qualifiedCardHtml, /Duplicate PR check/);
  assert.match(qualifiedCardHtml, /#45 \(Draft fix\)/);
  assert.match(qualifiedCardHtml, /Inspect context/);

  const sampleContext: RepoContextBundle = {
    id: "ctx-1",
    opportunity_id: null,
    repository_full_name: "example/repo",
    github_url: "https://github.com/example/repo",
    ref_requested: null,
    commit_sha: "abc123def456789",
    status: "ready",
    trust_warning: "Repository files are untrusted external content.",
    osv_status: "checked",
    detected_stack: {
      languages: ["Python", "TypeScript"],
      frameworks: ["fastapi", "next"],
      package_managers: ["pip", "npm"],
      test_commands: ["pytest", "npm test"],
      lint_commands: ["ruff check ."],
      ci_workflows: [".github/workflows/ci.yml"],
    },
    repo_map: {
      default_branch: "main",
      total_files: 42,
      truncated: false,
      directories: [{ path: "services", file_count: 20, sample_files: ["services/api/app/main.py"] }],
      entrypoints: ["services/api/app/main.py"],
      manifests: ["pyproject.toml"],
    },
    project_docs: [
      {
        name: "README",
        path: "README.md",
        sha256: "abc123",
        size_bytes: 120,
        truncated: false,
        content: "# Example Repo",
        untrusted: true,
      },
    ],
    dependencies: [],
    vulnerabilities: [
      {
        package: "fastapi",
        version: "0.115.0",
        ecosystem: "PyPI",
        osv_id: "GHSA-demo-1",
        summary: "Test advisory",
        severity: "MODERATE",
        fixed_versions: ["0.115.5"],
        reference_url: "https://osv.dev/vulnerability/GHSA-demo-1",
        caveat: "Unconfirmed until verified in sandbox.",
      },
    ],
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
  };

  const contextHtml = renderToStaticMarkup(
    React.createElement(ContextWorkspace, {
      contexts: [sampleContext],
      activeContext: sampleContext,
      loadingList: false,
      inspecting: false,
      deletingId: null,
      error: "",
      onSelectContext: () => {},
      onInspectUrl: () => {},
      onCancelInspect: () => {},
      onDeleteContext: () => {},
      onRefreshContexts: () => {},
    }),
  );

  assert.match(contextHtml, /Pinned Context/);
  assert.match(contextHtml, /abc123def456/);
  assert.match(contextHtml, /Untrusted content boundary/);
  assert.match(contextHtml, /Python, TypeScript/);
  assert.match(contextHtml, /Dependencies &amp; OSV \(1\)/);
});

test("TaskWorkspace renders Stage 4 bounded plan, scope controls, and audit trail", () => {
  const sampleTask: TaskDetail = {
    id: "task-1",
    opportunity_id: null,
    context_id: "ctx-1",
    repository_full_name: "example/repo",
    issue_number: 12,
    github_url: "https://github.com/example/repo/issues/12",
    pinned_commit_sha: "abc123def456",
    title: "Fix query parser edge case",
    task_description: "Handle blank query strings safely.",
    state: "awaiting_execution",
    execution_plan: {
      problem_statement: "Fix blank query parsing.",
      confirmed_facts: ["Pinned repository at abc123def456."],
      assumptions: ["Unit test suite has not executed in sandbox yet."],
      insufficient_context: false,
      recommended_action: "proceed",
      expected_behavior: "Return 422 on empty filter.",
      acceptance_criteria: ["Pass pytest"],
      proposed_approach: ["Validate input cleanly"],
      files_likely_to_change: ["src/parser.py"],
      files_must_not_change: [".github/workflows/**"],
      tests_to_add_or_modify: ["tests/test_parser.py"],
      validation_commands: ["pytest -q"],
      risks: ["Untrusted issue text"],
      estimated_complexity: "small",
      required_permissions: ["sandbox:read_write_workspace", "github:none"],
      budget: {
        max_tokens: 40000,
        max_wall_seconds: 600,
        max_retries: 2,
        max_cost_usd: 2,
        used_tokens: 0,
        used_seconds: 0,
        used_cost_usd: 0,
      },
      planner_provider: "deterministic-evidence",
    },
    scope_controls: {
      single_issue_only: true,
      pinned_commit_sha: "abc123def456",
      allowed_paths: ["src/parser.py"],
      prohibited_actions: ["github_write_without_approval"],
      competing_pr_checked: true,
      required_validation_checks: ["pytest -q"],
    },
    agent_provider: "deterministic-evidence",
    agent_model: "deterministic-evidence",
    run_id: null,
    budget: {
      max_tokens: 40000,
      max_wall_seconds: 600,
      max_retries: 2,
      max_cost_usd: 2,
      used_tokens: 0,
      used_seconds: 0,
      used_cost_usd: 0,
    },
    retry_count: 0,
    patch_metadata: {
      diff_text: "--- a/src/parser.py\n+++ b/src/parser.py\n@@ -1 +1,2 @@\n+# fixed\n",
      patch_sha256: "f1e2d3c4b5a69788",
      changed_files: ["src/parser.py"],
      added_lines: 1,
      deleted_lines: 0,
    },
    validation_results: {
      overall_status: "passed",
      patch_sha256: "f1e2d3c4b5a69788",
      checks: [
        {
          command: "pytest -q",
          category: "test",
          status: "passed",
          exit_code: 0,
          duration_ms: 420,
          passed_count: 14,
          failed_count: 0,
          skipped_count: 0,
          tool_version: "pytest 8.4",
          output_excerpt: "14 passed",
        },
      ],
      secret_findings: [],
      scope_findings: [],
      quality_warnings: [],
      blocking_issues: [],
      workspace_id: "ws-1",
      cleanup_verified: true,
      resource_usage: { cpu_ms: 210, peak_memory_mb: 120, disk_mb: 8, wall_seconds: 1 },
      validated_at: "2026-12-02T00:00:00Z",
    },
    error_detail: null,
    started_at: null,
    ended_at: null,
    created_at: "2026-12-02T00:00:00Z",
    updated_at: "2026-12-02T00:00:00Z",
    audit_events: [
      {
        id: "ev-1",
        task_id: "task-1",
        event_type: "plan_generated",
        from_state: "planning",
        to_state: "awaiting_execution",
        actor: "system",
        details: {},
        created_at: "2026-12-02T00:00:00Z",
      },
    ],
  };

  const taskWorkspaceProps = {
      activeContext: null,
      tasks: [sampleTask],
      activeTask: sampleTask,
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onExecuteTask: () => {},
      onRetryTask: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    onDeleteTask: () => {},
  };
  const html = renderToStaticMarkup(React.createElement(TaskWorkspace, taskWorkspaceProps));
  assert.match(html, /Re-plan with explicit file scope/);
  assert.match(html, /Generate plan with these paths/);

  const aiDisabledHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      ...taskWorkspaceProps,
      tasks: [{ ...sampleTask, state: "created" }],
      activeTask: { ...sampleTask, state: "created" },
      aiExecutionEnabled: false,
      onStartWorkflow: () => {},
    }),
  );
  const startButtonIndex = aiDisabledHtml.indexOf("Start end-to-end contribution");
  const startButtonOpen = aiDisabledHtml.lastIndexOf("<button", startButtonIndex);
  const startButtonClose = aiDisabledHtml.indexOf("</button>", startButtonIndex);
  assert.ok(startButtonIndex >= 0 && startButtonOpen >= 0 && startButtonClose >= 0);
  assert.match(aiDisabledHtml.slice(startButtonOpen, startButtonClose), /disabled=""/);
  assert.match(aiDisabledHtml, /End-to-end AI workflows are disabled because the server is in FREE_MODE/);


  const queuedWorkflowHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      ...taskWorkspaceProps,
      workflow: {
        id: "workflow-1",
        task_id: sampleTask.id,
        status: "queued",
        current_stage: "Develop",
        autonomy_policy: "review_before_submit",
        policy_version: 1,
        correlation_id: "workflow-correlation-1",
        retry_count: 0,
        max_retries: 3,
        last_error: "A previous Develop attempt failed.",
        started_at: null,
        ended_at: null,
        created_at: "2026-12-08T00:00:00Z",
        updated_at: "2026-12-08T00:00:00Z",
        stage_runs: [],
      },
    }),
  );
  assert.match(queuedWorkflowHtml, /Re-plan with explicit file scope/);
  assert.match(queuedWorkflowHtml, /Generate plan with these paths/);
  const formHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      ...taskWorkspaceProps,
      activeContext: { repository_full_name: "example/repo", commit_sha: "abcdef1234567" } as RepoContextBundle,
    }),
  );
  assert.match(formHtml, /<summary>Advanced limits<\/summary>/);
  assert.match(formHtml, /Budget: 40,000 tokens · 10 min timeout/);

  // Item 13: Activity Center run count casing, search placeholder and agent tooltip.
  const activityHtml = renderToStaticMarkup(
    React.createElement(ActivityCenter, {
      tasks: [sampleTask],
      jobs: [],
      activeTask: { ...sampleTask, agent_model: "a-very-long-model-name-that-would-overflow" },
      workflow: null,
      onSelectTask: () => {},
      onRefresh: () => {},
    }),
  );
  assert.match(activityHtml, /class="run-count">1 of 1 run</);
  assert.match(activityHtml, /placeholder="Search runs…"/);
  assert.match(activityHtml, /<strong title="deterministic-evidence · a-very-long-model-name-that-would-overflow">/);

  // Redis cooldown coordination timeouts are infrastructure failures, not GitHub quota events.
  const redisDetail = "Shared GitHub rate-limit coordination is unavailable.";
  const redisTask: TaskDetail = {
    ...sampleTask,
    state: "failed",
    error_detail: redisDetail,
    updated_at: "2026-12-09T02:34:27Z",
  };
  const redisWorkflow: WorkflowDetail = {
    id: "workflow-redis",
    task_id: redisTask.id,
    status: "failed",
    current_stage: "Develop",
    autonomy_policy: "review_before_submit",
    policy_version: 1,
    correlation_id: "workflow-redis-correlation",
    retry_count: 0,
    max_retries: 3,
    last_error: redisDetail,
    started_at: "2026-12-09T02:34:19Z",
    ended_at: "2026-12-09T02:34:27Z",
    created_at: "2026-12-09T02:34:19Z",
    updated_at: "2026-12-09T02:34:27Z",
    stage_runs: [{
      id: "stage-redis",
      workflow_id: "workflow-redis",
      stage_name: "Develop",
      stage_version: 1,
      attempt: 13,
      status: "failed",
      input_data: {},
      output_data: null,
      evidence: {},
      error_detail: redisDetail,
      started_at: "2026-12-09T02:34:19Z",
      ended_at: "2026-12-09T02:34:27Z",
      created_at: "2026-12-09T02:34:19Z",
      updated_at: "2026-12-09T02:34:27Z",
    }],
  };
  const redisIncidentHtml = renderToStaticMarkup(
    React.createElement(ActivityCenter, {
      tasks: [redisTask],
      jobs: [],
      activeTask: redisTask,
      workflow: redisWorkflow,
      aiExecutionEnabled: false,
      onSelectTask: () => {},
      onRefresh: () => {},
    }),
  );
  assert.match(redisIncidentHtml, /Redis \/ shared coordination/);
  assert.doesNotMatch(redisIncidentHtml, /Develop deferred by GitHub rate limit/);
  assert.match(redisIncidentHtml, /Develop failed/);
  assert.match(redisIncidentHtml, /AI workflow actions are disabled because the server is in FREE_MODE/);
  assert.match(redisIncidentHtml, /Retry from failed stage/);
  const retryButtonIndex = redisIncidentHtml.indexOf("Retry from failed stage");
  const retryButtonOpen = redisIncidentHtml.lastIndexOf("<button", retryButtonIndex);
  const retryButtonClose = redisIncidentHtml.indexOf("</button>", retryButtonIndex);
  assert.match(redisIncidentHtml.slice(retryButtonOpen, retryButtonClose), /disabled=""/);

  assert.match(html, /TASKS &amp; PRS · TASK PLANNING/);
  // Item 11: refresh button sits in the heading row; limits are in a disclosure;
  // long task titles keep the full text in a tooltip instead of being cut at 42 chars.
  assert.match(html, /class="saved-header task-heading-row"><div>[\s\S]*?<\/div><button[^>]*>Refresh tasks<\/button>/);
  assert.match(html, /title="[^"]+ · [^"]+"/);
  assert.match(html, /awaiting_execution/);
  assert.match(html, /Confirmed facts/);
  assert.match(html, /Assumptions \(unverified\)/);
  assert.match(html, /Audit trail \(1\)/);
  assert.match(html, /Run coding agent/);
  assert.match(html, /Generated patch diff review/);
  assert.match(html, /f1e2d3c4b5a69788/);
  assert.match(html, /Stage 5 validation report/);
  assert.match(html, /Workspace cleanup verified/);
  assert.match(html, /· by System/);

  const ownerActor = "user:55e874e3-aaaa-bbbb-cccc-ddddeeeeffff";
  const traceTask: TaskDetail = {
    ...sampleTask,
    state: "failed",
    error_detail: "409: Invalid task state transition from 'failed' to 'executing'",
    audit_events: [
      { ...sampleTask.audit_events[0], id: "ev-a", event_type: "task_state_changed", from_state: "planning", to_state: "planning", actor: ownerActor, actor_login: "aakashsiwach" },
      { ...sampleTask.audit_events[0], id: "ev-b", event_type: "task_retried", from_state: "failed", to_state: "awaiting_execution", actor: ownerActor, actor_login: "aakashsiwach" },
    ],
  };
  const traceHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      activeContext: null,
      tasks: [traceTask],
      activeTask: traceTask,
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      currentUserLogin: "aakashsiwach",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    }),
  );
  assert.match(traceHtml, /· by you/);
  assert.doesNotMatch(traceHtml, /55e874e3/);
  // The planning → planning no-op is hidden behind a toggle.
  assert.match(traceHtml, /Audit trail \(1\)/);
  assert.match(traceHtml, /Show 1 repeated status update/);
  assert.match(traceHtml, /already failed, so it could not move to executing/);
  assert.match(traceHtml, /Technical details/);

  const failedHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      activeContext: null,
      tasks: [{ ...sampleTask, state: "failed", error_detail: "Agent exceeded budget." }],
      activeTask: { ...sampleTask, state: "failed", error_detail: "Agent exceeded budget." },
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onExecuteTask: () => {},
      onValidateTask: () => {},
      onRetryTask: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    onDeleteTask: () => {},
    }),
  );
  assert.match(failedHtml, /Retry from failed stage/);
  assert.doesNotMatch(failedHtml, /Cancel run/);
  assert.doesNotMatch(failedHtml, /Run coding agent/);
  assert.match(failedHtml, /Agent exceeded budget\./);

  const validatingHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      activeContext: null,
      tasks: [{ ...sampleTask, state: "validating" }],
      activeTask: { ...sampleTask, state: "validating" },
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onValidateTask: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    onDeleteTask: () => {},
    }),
  );
  assert.match(validatingHtml, /Run Stage 5 validation/);

  const cancelledHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      activeContext: null,
      tasks: [{ ...sampleTask, state: "cancelled" }],
      activeTask: { ...sampleTask, state: "cancelled" },
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onExecuteTask: () => {},
      onRetryTask: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    onDeleteTask: () => {},
    }),
  );
  assert.doesNotMatch(cancelledHtml, /Cancel run/);
  assert.doesNotMatch(cancelledHtml, /Regenerate plan/);
  assert.doesNotMatch(cancelledHtml, /Retry from failed stage/);
  assert.match(cancelledHtml, /Delete task/);

  const reviewHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      activeContext: null,
      tasks: [{ ...sampleTask, state: "awaiting_review" }],
      activeTask: { ...sampleTask, state: "awaiting_review" },
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onApproveTask: () => {},
      onRejectTask: () => {},
      onReviseTask: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    onDeleteTask: () => {},
    }),
  );
  assert.match(reviewHtml, /Stage 6 · Human review &amp; explicit approval gate/);
  assert.match(reviewHtml, /Approve exact patch/);
  assert.match(reviewHtml, /Request revision/);
  assert.match(reviewHtml, /Reject patch/);

  const approvedPrHtml = renderToStaticMarkup(
    React.createElement(TaskWorkspace, {
      activeContext: null,
      tasks: [{ ...sampleTask, state: "approved" }],
      activeTask: {
        ...sampleTask,
        state: "approved",
        approvals: [
          {
            id: "ap-1",
            task_id: "task-1",
            decision: "approved",
            patch_sha256: "f1e2d3c4b5a69788",
            validation_waived: false,
            waiver_reason: null,
            comment: "LGTM",
            actor: "user:1",
            created_at: "2026-12-02T00:00:00Z",
          },
        ],
      },
      loadingList: false,
      creating: false,
      planningTaskId: null,
      cancellingTaskId: null,
      error: "",
      onSelectTask: () => {},
      onCreateTask: () => {},
      onGeneratePlan: () => {},
      onCreatePullRequest: () => {},
      onCancelTask: () => {},
      onRefreshTasks: () => {},
    onDeleteTask: () => {},
    }),
  );
  assert.match(approvedPrHtml, /Stage 7 · Submit this task&#x27;s single draft pull request/);
  assert.match(approvedPrHtml, /Create single draft PR/);
  assert.match(approvedPrHtml, /Human approval history \(1\)/);

  const opsHtml = renderToStaticMarkup(
    React.createElement(OperationsPanel, {
      metrics: {
        total_tasks: 4,
        completed_tasks: 2,
        failed_tasks: 1,
        validation_passed_tasks: 3,
        total_pull_requests: 2,
        merged_pull_requests: 1,
        closed_pull_requests: 0,
        total_tokens_used: 4200,
        total_wall_seconds: 18,
        total_cost_usd: 0.12,
      },
      sandboxQuota: {
        period_month: "2026-12",
        provider: "vercel",
        configured: true,
        used_cpu_ms: 12000,
        monthly_cpu_limit_ms: 14400000,
        remaining_cpu_ms: 14388000,
        total_runs_this_month: 3,
        monthly_run_limit: 150,
        user_runs_this_month: 3,
        per_user_monthly_run_limit: 30,
        active_sandboxes: 0,
        max_concurrent_sandboxes: 2,
        soft_warning: false,
        circuit_breaker_tripped: false,
        circuit_breaker_reason: null,
        accounting_note: "Vercel Hobby usage remains authoritative.",
      },
      readiness: {
        status: "degraded",
        service: "oss-contributor-api",
        database: { status: "ok" },
        sandbox: { status: "ok" },
        auth: { status: "ok" },
        redis: {
          status: "error",
          detail: "Redis unreachable (ConnectionError); using process-local rate limits until it reconnects.",
        },
        sandbox_provider: "vercel",
        sandbox_configured: true,
        free_tier_mode: true,
      },
      preferences: {
        id: "pref-1",
        preferred_languages: ["TypeScript"],
        preferred_topics: ["cli"],
        excluded_repositories: ["org/ignored"],
        daily_task_limit: 5,
        default_max_tokens: 40000,
        default_max_wall_seconds: 600,
        schedule_enabled: true,
        autonomous_workflow_enabled: false,
        schedule_cron: "0 9 * * *",
        ci_monitor_enabled: false,
        ci_repair_enabled: false,
        ci_monitor_cron: "30 17 * * *",
        retention_days: 90,
        created_at: "2026-12-02T00:00:00Z",
        updated_at: "2026-12-02T00:00:00Z",
      },
      jobs: [
        {
          id: "job-1",
          job_type: "scheduled_discovery",
          idempotency_key: null,
          status: "queued",
          payload: {},
          result: null,
          error_detail: null,
          attempts: 0,
          max_attempts: 3,
          cancel_requested: false,
          run_after: "2026-12-02T00:00:00Z",
          created_at: "2026-12-02T00:00:00Z",
          updated_at: "2026-12-02T00:00:00Z",
          completed_at: null,
        },
      ],
      loading: false,
      savingPrefs: false,
      runningJob: false,
      onRefresh: () => {},
      onSavePreferences: () => {},
      onEnqueueJob: () => {},
      onRunNextJob: () => {},
      onCancelJob: () => {},
    }),
  );
  assert.match(opsHtml, /SETTINGS · PREFERENCES, JOBS &amp; METRICS/);
  assert.match(opsHtml, /2\/4 completed/);
  assert.match(opsHtml, /Isolated sandbox \(vercel\)/);
  assert.match(opsHtml, /12 s \/ 4 h/);
  assert.match(opsHtml, /Daily at 09:00 UTC/);
  assert.match(opsHtml, /not whether the contribution\s+succeeded/);
  assert.match(opsHtml, /<summary>Diagnostic details<\/summary>/);
  assert.match(opsHtml, /FREE_TIER_MODE active/);
  assert.match(opsHtml, /<strong>Redis \/ rate limits<\/strong><span><strong>error<\/strong>/);
  assert.match(opsHtml, /using process-local rate limits until it reconnects/);
  assert.match(opsHtml, /scheduled discovery/);
  assert.match(opsHtml, /Save preferences/);
});


test("AgentProfilesPanel renders the per-user agent profile editor shell", () => {
  const html = renderToStaticMarkup(
    React.createElement(AgentProfilesPanel, {
      apiBaseUrl: "http://localhost:8000",
    }),
  );

  assert.match(html, /Agent Profiles/);
  assert.match(html, /Role instructions/);
  assert.match(html, /Test agent/);
  assert.match(html, /For the active Coding profile, repository.read and sandbox.write gate the single-agent workflow/);
});


test("setup readiness requires a validated enabled provider and an enabled matching agent", () => {
  const provider = {
    provider: "openrouter",
    configured: true,
    enabled: true,
    last_validation_status: "valid",
    last_validated_at: "2026-12-03T10:00:00Z",
  };
  const agent = {
    role: "coding",
    name: "Coding",
    configured: true,
    enabled: true,
    provider: "openrouter",
    model: "openai/gpt-4.1",
    last_test_run_status: "completed",
    last_test_run_at: "2026-12-03T10:01:00Z",
    allowed_tools: ["repository.read", "sandbox.write"],
  };

  assert.equal(isProviderReady(provider), true);
  assert.equal(isProviderReady({ ...provider, last_validation_status: "not_tested" }), false);
  assert.equal(isProviderReady({ ...provider, last_validation_status: "invalid_model" }), false);
  assert.equal(hasReadyAgent([agent], [provider]), true);
  assert.equal(hasReadyAgent([agent], []), false);
  assert.equal(hasReadyAgent([{ ...agent, enabled: false }], [provider]), false);
  assert.equal(hasReadyAgent([{ ...agent, last_test_run_status: "failed" }], [provider]), false);
  assert.equal(hasReadyAgent([{ ...agent, last_test_run_status: null }], [provider]), false);
  assert.equal(hasReadyAgent([{ ...agent, last_test_run_at: "2026-12-03T09:59:00Z" }], [provider]), false);
  assert.equal(hasReadyAgent([{ ...agent, allowed_tools: ["repository.read"] }], [provider]), false);
});

test("SetupChecklist requires GitHub only and presents AI as optional", () => {
  const html = renderToStaticMarkup(
    React.createElement(SetupChecklist, {
      apiBaseUrl: "http://localhost:8000",
      githubConnected: true,
      githubWriteAuthorized: false,
      onReauthorizeGitHub: () => {},
      onConfigureAgent: () => {},
      onSetupStatusChange: () => {},
    }),
  );

  assert.match(html, /GITHUB CONNECTED · AI OPTIONAL/);
  assert.match(html, /Connect your GitHub account/);
  assert.match(html, /AI assistance \(optional\)/);
  assert.match(html, /Configure optional AI assistance/);
  assert.match(html, /Read and discovery features are available without GitHub write access/);
  assert.equal((html.match(/class="setup-step(?: complete)?"/g) || []).length, 2);
});


test("RepositoryAccessNotice explains a missing GitHub app installation", () => {
  const html = renderToStaticMarkup(
    React.createElement(RepositoryAccessNotice, {
      reason: "app_not_installed",
      installUrl: "https://github.com/apps/oss-contributor-ai/installations/new",
    }),
  );
  assert.match(html, /Install the GitHub app on your repositories/);
  assert.match(html, /href="https:\/\/github.com\/apps\/oss-contributor-ai\/installations\/new"/);

  const granted = renderToStaticMarkup(
    React.createElement(RepositoryAccessNotice, {
      reason: "no_repositories_granted",
      installUrl: "javascript:alert(1)",
    }),
  );
  assert.match(granted, /Grant the GitHub app access to repositories/);
  assert.doesNotMatch(granted, /javascript:/);
  assert.match(granted, /Ask the workspace owner/);
});

test("saved opportunity card omits the Updated chip when the source time is unknown", () => {
  const savedHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Fix parser",
      htmlUrl: "https://github.com/example/repo/issues/1",
      updatedAt: null,
      savedAt: "2026-12-01T10:00:00Z",
    }),
  );
  assert.doesNotMatch(savedHtml, /Updated/);
  assert.doesNotMatch(savedHtml, /unknown/);
  assert.match(savedHtml, /Saved /);

  const liveHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Fix parser",
      htmlUrl: "https://github.com/example/repo/issues/1",
      updatedAt: "2026-11-30T10:00:00Z",
    }),
  );
  assert.match(liveHtml, /Updated /);
});

test("setup checklist ignores window focus within 60s of the last successful check", () => {
  assert.equal(FOCUS_REFRESH_COOLDOWN_MS, 60_000);
  assert.equal(shouldRefreshOnFocus(null, 1_000), true);
  assert.equal(shouldRefreshOnFocus(100_000, 100_000 + 59_999), false);
  assert.equal(shouldRefreshOnFocus(100_000, 100_000 + 60_000), true);
});


test("EngineeringInsights exposes the Build Monitor, contribution feedback, and quality evidence workspace", () => {
  const html = renderToStaticMarkup(
    React.createElement(EngineeringInsights, { apiBaseUrl: "https://api.example.test" }),
  );

  assert.match(html, /GitHub Actions Build Monitor/);
  assert.match(html, /My pull requests/);
  assert.match(html, /Code quality &amp; security/);
  assert.match(html, /Enter a repository and load its recent GitHub Actions runs/);
  assert.match(html, /No authored pull requests were found/);
  assert.match(html, /No saved scan evidence yet/);
});


test("MCP connection settings exposes least-privilege executor and contribution scopes", () => {
  const markup = renderToStaticMarkup(
    React.createElement(MCPConnectionPanel, { apiBaseUrl: "http://localhost:8000" }),
  );
  assert.match(markup, /external coding-executor patch/);
  assert.match(markup, /Approve the exact validated patch digest/);
  assert.match(markup, /Create draft pull requests after approval/);
});
