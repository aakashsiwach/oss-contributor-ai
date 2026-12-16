import { asNonEmptyString, asStringArray } from "./intelligence";

export type TaskState =
  | "created"
  | "qualifying"
  | "context_building"
  | "analyzing"
  | "planning"
  | "awaiting_execution"
  | "executing"
  | "validating"
  | "awaiting_review"
  | "approved"
  | "rejected"
  | "revision_requested"
  | "completed"
  | "failed"
  | "cancelled"
  | "expired";

export type RecommendedPlanAction = "proceed" | "request_more_context" | "reject";

export type ExecutionBudget = {
  max_tokens: number;
  max_wall_seconds: number;
  max_retries: number;
  max_cost_usd: number;
  used_tokens: number;
  used_seconds: number;
  used_cost_usd: number;
};

export type TaskScopeControls = {
  single_issue_only: boolean;
  pinned_commit_sha: string;
  allowed_paths: string[];
  prohibited_actions: string[];
  competing_pr_checked: boolean;
  required_validation_checks: string[];
};

export type StructuredTaskPlan = {
  problem_statement: string;
  confirmed_facts: string[];
  assumptions: string[];
  insufficient_context: boolean;
  recommended_action: RecommendedPlanAction;
  expected_behavior: string;
  acceptance_criteria: string[];
  proposed_approach: string[];
  files_likely_to_change: string[];
  files_must_not_change: string[];
  tests_to_add_or_modify: string[];
  validation_commands: string[];
  risks: string[];
  estimated_complexity: "trivial" | "small" | "medium" | "large";
  required_permissions: string[];
  budget: ExecutionBudget;
  planner_provider: string;
};

export type PatchMetadata = {
  diff_text: string;
  patch_sha256: string;
  changed_files: string[];
  added_lines: number;
  deleted_lines: number;
};

export type ValidationCheckResult = {
  command: string;
  category: string;
  status: "passed" | "failed" | "skipped" | "error";
  exit_code: number | null;
  duration_ms: number;
  passed_count: number;
  failed_count: number;
  skipped_count: number;
  tool_version: string | null;
  output_excerpt: string;
};

export type ValidationReport = {
  overall_status: "passed" | "failed" | "incomplete";
  patch_sha256: string;
  checks: ValidationCheckResult[];
  secret_findings: { pattern_name: string; file_path: string; line_number: number; detail: string }[];
  scope_findings: string[];
  quality_warnings: string[];
  blocking_issues: string[];
  workspace_id: string | null;
  cleanup_verified: boolean;
  resource_usage: { cpu_ms: number; peak_memory_mb: number; disk_mb: number; wall_seconds: number };
  validated_at: string;
};

export type TaskAuditEvent = {
  id: string;
  task_id: string;
  event_type: string;
  from_state: string | null;
  to_state: string | null;
  actor: string;
  /** GitHub login when the actor is the task owner (API >= 2026-12-05). */
  actor_login?: string | null;
  details: Record<string, unknown>;
  created_at: string;
};

export type ContributionTask = {
  id: string;
  opportunity_id: string | null;
  context_id: string | null;
  repository_full_name: string;
  issue_number: number | null;
  github_url: string;
  pinned_commit_sha: string;
  title: string;
  task_description: string;
  state: TaskState;
  execution_plan: StructuredTaskPlan | null;
  scope_controls: TaskScopeControls;
  agent_provider: string | null;
  agent_model: string | null;
  run_id: string | null;
  budget: ExecutionBudget;
  retry_count: number;
  patch_metadata: PatchMetadata | null;
  validation_results: ValidationReport | null;
  error_detail: string | null;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
  updated_at: string;
};

export type TaskApproval = {
  id: string;
  task_id: string;
  decision: "approved" | "rejected" | "revision_requested";
  patch_sha256: string | null;
  validation_waived: boolean;
  waiver_reason: string | null;
  comment: string;
  actor: string;
  created_at: string;
};

export type ContributionPullRequest = {
  id: string;
  task_id: string;
  approval_id: string;
  repository_full_name: string;
  fork_full_name: string;
  branch_name: string;
  pr_number: number;
  pr_url: string;
  title: string;
  body: string;
  patch_sha256: string;
  draft: boolean;
  pr_state: "open" | "closed" | "merged";
  ci_status: "pending" | "success" | "failure" | "unknown";
  maintainer_outcome: "pending" | "changes_requested" | "approved" | "merged" | "closed";
  last_synced_at: string | null;
  created_at: string;
  updated_at: string;
};

export type TaskDetail = ContributionTask & {
  audit_events: TaskAuditEvent[];
  approvals?: TaskApproval[];
  pull_request?: ContributionPullRequest | null;
};

export type UserPreferences = {
  id: string;
  preferred_languages: string[];
  preferred_topics: string[];
  excluded_repositories: string[];
  daily_task_limit: number;
  default_max_tokens: number;
  default_max_wall_seconds: number;
  schedule_enabled: boolean;
  autonomous_workflow_enabled: boolean;
  schedule_cron: string;
  ci_monitor_enabled: boolean;
  ci_repair_enabled: boolean;
  ci_monitor_cron: string;
  retention_days: number;
  created_at: string;
  updated_at: string;
};

export type UserPreferenceUpdatePayload = Omit<UserPreferences, "id" | "created_at" | "updated_at">;

export type ContributionWorkflowStatus =
  | "queued" | "running" | "paused" | "completed" | "failed" | "cancelled";

export type WorkflowStageRun = {
  id: string;
  workflow_id: string;
  stage_name: string;
  stage_version: number;
  attempt: number;
  status: "queued" | "running" | "succeeded" | "failed" | "skipped" | "cancelled";
  input_data: Record<string, unknown>;
  output_data: Record<string, unknown> | null;
  evidence: Record<string, unknown>;
  error_detail: string | null;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
  updated_at: string;
};

export type ContributionWorkflow = {
  id: string;
  task_id: string;
  status: ContributionWorkflowStatus;
  current_stage: string;
  autonomy_policy: "review_before_submit" | "autonomous_pr_submission";
  policy_version: number;
  correlation_id: string;
  retry_count: number;
  max_retries: number;
  last_error: string | null;
  started_at: string | null;
  ended_at: string | null;
  created_at: string;
  updated_at: string;
};

export type WorkflowDetail = ContributionWorkflow & {
  stage_runs: WorkflowStageRun[];
};

export type BackgroundJob = {
  id: string;
  job_type: "scheduled_discovery" | "autonomous_discovery" | "pr_status_sync" | "retention_cleanup" | "contribution_workflow" | "ci_health_scan";
  idempotency_key: string | null;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled" | "dead_letter";
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error_detail: string | null;
  attempts: number;
  max_attempts: number;
  cancel_requested: boolean;
  run_after: string;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
};

export type BackgroundJobListResponse = {
  total_count: number;
  page: number;
  per_page: number;
  items: BackgroundJob[];
};

export type MetricsSummary = {
  total_tasks: number;
  completed_tasks: number;
  failed_tasks: number;
  validation_passed_tasks: number;
  total_pull_requests: number;
  merged_pull_requests: number;
  closed_pull_requests: number;
  total_tokens_used: number;
  total_wall_seconds: number;
  total_cost_usd: number;
};

export type SandboxQuotaSummary = {
  period_month: string;
  provider: string;
  configured: boolean;
  used_cpu_ms: number;
  monthly_cpu_limit_ms: number;
  remaining_cpu_ms: number;
  total_runs_this_month: number;
  monthly_run_limit: number;
  user_runs_this_month: number;
  per_user_monthly_run_limit: number;
  active_sandboxes: number;
  max_concurrent_sandboxes: number;
  soft_warning: boolean;
  circuit_breaker_tripped: boolean;
  circuit_breaker_reason: string | null;
  accounting_note: string;
};

export type ReadinessSummary = {
  status: "ready" | "degraded" | "not_ready";
  service: string;
  database: { status: string; code?: string | null; detail?: string | null };
  sandbox: { status: string; code?: string | null; detail?: string | null };
  auth: { status: string; code?: string | null; detail?: string | null };
  /** Shared rate-limit backend. Optional for compatibility with older API builds. */
  redis?: { status: string; code?: string | null; detail?: string | null };
  ai_provider?: { status: string; code?: string | null; detail?: string | null };
  webhooks?: { status: string; code?: string | null; detail?: string | null };
  sandbox_provider: string;
  sandbox_configured: boolean;
  free_tier_mode: boolean;
};

export type TaskListResponse = {
  total_count: number;
  page: number;
  per_page: number;
  items: ContributionTask[];
};

export type CreateTaskPayload = {
  context_id: string;
  opportunity_id?: string | null;
  github_url?: string;
  title: string;
  task_description?: string;
  allowed_paths?: string[];
  budget?: Partial<ExecutionBudget>;
};

export type PlanTaskPayload = {
  provider?: string;
  allowed_paths?: string[];
};

export const TERMINAL_TASK_STATES = new Set<TaskState>([
  "completed",
  "rejected",
  "cancelled",
  "expired",
]);

function normalizeBudget(raw: unknown): ExecutionBudget {
  const b = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    max_tokens: typeof b.max_tokens === "number" ? b.max_tokens : 60000,
    max_wall_seconds: typeof b.max_wall_seconds === "number" ? b.max_wall_seconds : 600,
    max_retries: typeof b.max_retries === "number" ? b.max_retries : 2,
    max_cost_usd: typeof b.max_cost_usd === "number" ? b.max_cost_usd : 2.0,
    used_tokens: typeof b.used_tokens === "number" ? b.used_tokens : 0,
    used_seconds: typeof b.used_seconds === "number" ? b.used_seconds : 0,
    used_cost_usd: typeof b.used_cost_usd === "number" ? b.used_cost_usd : 0,
  };
}

function normalizeScope(raw: unknown): TaskScopeControls {
  const s = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  return {
    single_issue_only: s.single_issue_only !== false,
    pinned_commit_sha: asNonEmptyString(s.pinned_commit_sha) ?? "",
    allowed_paths: asStringArray(s.allowed_paths),
    prohibited_actions: asStringArray(s.prohibited_actions),
    competing_pr_checked: Boolean(s.competing_pr_checked),
    required_validation_checks: asStringArray(s.required_validation_checks),
  };
}

function normalizePlan(raw: unknown): StructuredTaskPlan | null {
  if (!raw || typeof raw !== "object") {
    return null;
  }
  const p = raw as Record<string, unknown>;
  const problem = asNonEmptyString(p.problem_statement);
  const expected = asNonEmptyString(p.expected_behavior);
  if (!problem || !expected) {
    return null;
  }
  const action = p.recommended_action;
  const recommended_action: RecommendedPlanAction =
    action === "reject" || action === "request_more_context" ? action : "proceed";
  const complexity = p.estimated_complexity;
  const estimated_complexity: StructuredTaskPlan["estimated_complexity"] =
    complexity === "trivial" ||
    complexity === "small" ||
    complexity === "medium" ||
    complexity === "large"
      ? complexity
      : "small";
  return {
    problem_statement: problem,
    confirmed_facts: asStringArray(p.confirmed_facts),
    assumptions: asStringArray(p.assumptions),
    insufficient_context: Boolean(p.insufficient_context),
    recommended_action,
    expected_behavior: expected,
    acceptance_criteria: asStringArray(p.acceptance_criteria),
    proposed_approach: asStringArray(p.proposed_approach),
    files_likely_to_change: asStringArray(p.files_likely_to_change),
    files_must_not_change: asStringArray(p.files_must_not_change),
    tests_to_add_or_modify: asStringArray(p.tests_to_add_or_modify),
    validation_commands: asStringArray(p.validation_commands),
    risks: asStringArray(p.risks),
    estimated_complexity,
    required_permissions: asStringArray(p.required_permissions),
    budget: normalizeBudget(p.budget),
    planner_provider: asNonEmptyString(p.planner_provider) ?? "deterministic-evidence",
  };
}

export function normalizeTask(raw: unknown): ContributionTask {
  if (!raw || typeof raw !== "object") {
    throw new Error("Invalid task payload.");
  }
  const item = raw as Record<string, unknown>;
  const id = asNonEmptyString(item.id);
  const repo = asNonEmptyString(item.repository_full_name);
  const githubUrl = asNonEmptyString(item.github_url);
  const sha = asNonEmptyString(item.pinned_commit_sha);
  const title = asNonEmptyString(item.title);
  const state = asNonEmptyString(item.state) as TaskState | null;
  if (!id || !repo || !githubUrl || !sha || !title || !state) {
    throw new Error("Task response is missing required identity or lifecycle fields.");
  }
  return {
    id,
    opportunity_id: asNonEmptyString(item.opportunity_id),
    context_id: asNonEmptyString(item.context_id),
    repository_full_name: repo,
    issue_number: typeof item.issue_number === "number" ? item.issue_number : null,
    github_url: githubUrl,
    pinned_commit_sha: sha,
    title,
    task_description: typeof item.task_description === "string" ? item.task_description : "",
    state,
    execution_plan: normalizePlan(item.execution_plan),
    scope_controls: normalizeScope(item.scope_controls),
    agent_provider: asNonEmptyString(item.agent_provider),
    agent_model: asNonEmptyString(item.agent_model),
    run_id: asNonEmptyString(item.run_id),
    budget: normalizeBudget(item.budget),
    retry_count: typeof item.retry_count === "number" ? item.retry_count : 0,
    patch_metadata:
      item.patch_metadata &&
      typeof item.patch_metadata === "object" &&
      typeof (item.patch_metadata as Record<string, unknown>).patch_sha256 === "string"
        ? {
            diff_text: String((item.patch_metadata as Record<string, unknown>).diff_text ?? ""),
            patch_sha256: String((item.patch_metadata as Record<string, unknown>).patch_sha256),
            changed_files: asStringArray(
              (item.patch_metadata as Record<string, unknown>).changed_files,
            ),
            added_lines: Number((item.patch_metadata as Record<string, unknown>).added_lines ?? 0),
            deleted_lines: Number(
              (item.patch_metadata as Record<string, unknown>).deleted_lines ?? 0,
            ),
          }
        : null,
    validation_results:
      item.validation_results &&
      typeof item.validation_results === "object" &&
      typeof (item.validation_results as Record<string, unknown>).overall_status === "string"
        ? (item.validation_results as ValidationReport)
        : null,
    error_detail: asNonEmptyString(item.error_detail),
    started_at: asNonEmptyString(item.started_at),
    ended_at: asNonEmptyString(item.ended_at),
    created_at: asNonEmptyString(item.created_at) ?? new Date(0).toISOString(),
    updated_at: asNonEmptyString(item.updated_at) ?? new Date(0).toISOString(),
  };
}

export function normalizeTaskDetail(raw: unknown): TaskDetail {
  const base = normalizeTask(raw);
  const item = raw as Record<string, unknown>;
  const rawEvents = Array.isArray(item.audit_events) ? item.audit_events : [];
  const audit_events: TaskAuditEvent[] = rawEvents
    .filter((ev): ev is Record<string, unknown> => Boolean(ev && typeof ev === "object"))
    .map((ev) => ({
      id: asNonEmptyString(ev.id) ?? "",
      task_id: asNonEmptyString(ev.task_id) ?? base.id,
      event_type: asNonEmptyString(ev.event_type) ?? "event",
      from_state: asNonEmptyString(ev.from_state),
      to_state: asNonEmptyString(ev.to_state),
      actor: asNonEmptyString(ev.actor) ?? "system",
      actor_login: asNonEmptyString(ev.actor_login) ?? null,
      details:
        ev.details && typeof ev.details === "object"
          ? (ev.details as Record<string, unknown>)
          : {},
      created_at: asNonEmptyString(ev.created_at) ?? base.created_at,
    }));
  const approvals: TaskApproval[] = Array.isArray(item.approvals)
    ? (item.approvals as TaskApproval[])
    : [];
  const pull_request =
    item.pull_request && typeof item.pull_request === "object"
      ? (item.pull_request as ContributionPullRequest)
      : null;
  return { ...base, audit_events, approvals, pull_request };
}

export function normalizeTaskList(raw: unknown): TaskListResponse {
  if (!raw || typeof raw !== "object") {
    throw new Error("Invalid task list response.");
  }
  const obj = raw as Record<string, unknown>;
  const items = Array.isArray(obj.items) ? obj.items.map(normalizeTask) : [];
  return {
    total_count: typeof obj.total_count === "number" ? obj.total_count : items.length,
    page: typeof obj.page === "number" ? obj.page : 1,
    per_page: typeof obj.per_page === "number" ? obj.per_page : 20,
    items,
  };
}


export function normalizeWorkflowDetail(raw: unknown): WorkflowDetail {
  if (!raw || typeof raw !== "object") {
    throw new Error("Invalid contribution workflow payload.");
  }
  const item = raw as Record<string, unknown>;
  const id = asNonEmptyString(item.id);
  const taskId = asNonEmptyString(item.task_id);
  const correlationId = asNonEmptyString(item.correlation_id);
  const status = asNonEmptyString(item.status) as ContributionWorkflowStatus | null;
  const policy = asNonEmptyString(item.autonomy_policy);
  const currentStage = asNonEmptyString(item.current_stage);
  if (!id || !taskId || !correlationId || !status || !currentStage ||
      (policy !== "review_before_submit" && policy !== "autonomous_pr_submission")) {
    throw new Error("Contribution workflow response is missing required fields.");
  }
  const runs = Array.isArray(item.stage_runs) ? item.stage_runs : [];
  return {
    id,
    task_id: taskId,
    correlation_id: correlationId,
    status,
    current_stage: currentStage,
    autonomy_policy: policy,
    policy_version: typeof item.policy_version === "number" ? item.policy_version : 1,
    retry_count: typeof item.retry_count === "number" ? item.retry_count : 0,
    max_retries: typeof item.max_retries === "number" ? item.max_retries : 2,
    last_error: typeof item.last_error === "string" ? item.last_error : null,
    started_at: typeof item.started_at === "string" ? item.started_at : null,
    ended_at: typeof item.ended_at === "string" ? item.ended_at : null,
    created_at: typeof item.created_at === "string" ? item.created_at : "",
    updated_at: typeof item.updated_at === "string" ? item.updated_at : "",
    stage_runs: runs.map((rawRun) => {
      const run = (rawRun && typeof rawRun === "object" ? rawRun : {}) as Record<string, unknown>;
      const runStatus = asNonEmptyString(run.status);
      const allowedStatus: WorkflowStageRun["status"] =
        runStatus === "running" || runStatus === "succeeded" || runStatus === "failed" ||
        runStatus === "skipped" || runStatus === "cancelled" ? runStatus : "queued";
      return {
        id: asNonEmptyString(run.id) ?? "",
        workflow_id: asNonEmptyString(run.workflow_id) ?? id,
        stage_name: asNonEmptyString(run.stage_name) ?? "Unknown",
        stage_version: typeof run.stage_version === "number" ? run.stage_version : 1,
        attempt: typeof run.attempt === "number" ? run.attempt : 1,
        status: allowedStatus,
        input_data: (run.input_data && typeof run.input_data === "object" ? run.input_data : {}) as Record<string, unknown>,
        output_data: (run.output_data && typeof run.output_data === "object" ? run.output_data : null) as Record<string, unknown> | null,
        evidence: (run.evidence && typeof run.evidence === "object" ? run.evidence : {}) as Record<string, unknown>,
        error_detail: typeof run.error_detail === "string" ? run.error_detail : null,
        started_at: typeof run.started_at === "string" ? run.started_at : null,
        ended_at: typeof run.ended_at === "string" ? run.ended_at : null,
        created_at: typeof run.created_at === "string" ? run.created_at : "",
        updated_at: typeof run.updated_at === "string" ? run.updated_at : "",
      };
    }),
  };
}
