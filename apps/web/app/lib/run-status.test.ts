import assert from "node:assert/strict";
import test from "node:test";
import {
  availableRunActions,
  completedStageCount,
  isTaskActive,
  runDurationSeconds,
  runRetries,
  stageViews,
  workflowForTask,
} from "./run-status";
import type { ContributionTask, WorkflowDetail, WorkflowStageRun } from "./tasks";

const T0 = "2026-12-04T10:00:00Z";

function task(overrides: Partial<ContributionTask> = {}): ContributionTask {
  return {
    id: "task-1",
    opportunity_id: null,
    context_id: null,
    repository_full_name: "smresponsibilities/diypets",
    issue_number: 63,
    github_url: "https://github.com/smresponsibilities/diypets/issues/63",
    pinned_commit_sha: "a".repeat(40),
    title: "[Mascot][Good First] Duck plus opt-in cheeky Goose mascot (bird)",
    task_description: "",
    state: "failed",
    execution_plan: null,
    scope_controls: { allowed_paths: [], protected_paths: [], safe_commands: [], max_changed_files: 5 },
    agent_provider: null,
    agent_model: null,
    run_id: null,
    budget: {
      max_tokens: 60000, max_wall_seconds: 600, max_retries: 2, max_cost_usd: 2,
      used_tokens: 0, used_seconds: 0, used_cost_usd: 0,
    },
    retry_count: 2,
    patch_metadata: null,
    validation_results: null,
    error_detail: "409: Invalid task state transition from 'failed' to 'executing'",
    started_at: T0,
    ended_at: null,
    created_at: T0,
    updated_at: "2026-12-04T10:30:00Z",
    ...overrides,
  } as ContributionTask;
}

function run(stage: string, status: WorkflowStageRun["status"], attempt = 1, extra: Partial<WorkflowStageRun> = {}): WorkflowStageRun {
  return {
    id: `${stage}-${attempt}`,
    workflow_id: "wf-1",
    stage_name: stage,
    stage_version: 1,
    attempt,
    status,
    input_data: {},
    output_data: null,
    evidence: {},
    error_detail: status === "failed" ? "boom" : null,
    started_at: T0,
    ended_at: status === "running" || status === "queued" ? null : "2026-12-04T10:01:00Z",
    created_at: T0,
    updated_at: T0,
    ...extra,
  };
}

function failedWorkflow(overrides: Partial<WorkflowDetail> = {}): WorkflowDetail {
  return {
    id: "wf-1",
    task_id: "task-1",
    status: "failed",
    current_stage: "Develop",
    autonomy_policy: "review_before_submit",
    policy_version: 1,
    correlation_id: "corr-1234567890",
    retry_count: 1,
    max_retries: 2,
    last_error: "Develop failed",
    started_at: T0,
    ended_at: "2026-12-04T10:20:00Z",
    created_at: T0,
    updated_at: "2026-12-04T10:20:00Z",
    stage_runs: [
      run("Discover", "succeeded"),
      run("Understand", "succeeded"),
      run("Qualify", "succeeded"),
      run("Plan", "succeeded"),
      run("Develop", "failed", 1),
      run("Develop", "failed", 2),
    ],
    ...overrides,
  };
}

test("a failed run is not counted as an active pipeline", () => {
  assert.equal(isTaskActive(task({ state: "failed" })), false);
  assert.equal(isTaskActive(task({ state: "executing" })), true);
  assert.equal(isTaskActive(task({ state: "awaiting_review" })), true);
});

test("duration of a failed run stops at the terminal timestamp", () => {
  const later = new Date("2026-12-05T08:00:00Z").getTime();
  // Workflow ended 20 minutes after start; the clock 22h later must not change that.
  assert.equal(runDurationSeconds(task(), failedWorkflow(), later), 20 * 60);
  // Without a workflow, fall back to the task's last update for a failed task.
  assert.equal(runDurationSeconds(task(), null, later), 30 * 60);
  // A running task keeps counting.
  const running = task({ state: "executing", updated_at: T0 });
  assert.equal(runDurationSeconds(running, null, new Date("2026-12-04T10:05:00Z").getTime()), 300);
});

test("one retry counter: the workflow's when present, else the task's", () => {
  assert.deepEqual(runRetries(task(), failedWorkflow()), { used: 1, max: 2 });
  assert.deepEqual(runRetries(task(), null), { used: 2, max: 2 });
});

test("stage views use the latest attempt and agree on completed count", () => {
  const stages = stageViews(failedWorkflow());
  assert.equal(stages.length, 8);
  assert.equal(completedStageCount(stages), 4);
  const develop = stages.find((stage) => stage.name === "Develop")!;
  assert.equal(develop.status, "failed");
  assert.equal(develop.run?.attempt, 2);
  assert.equal(stages.find((stage) => stage.name === "Test")!.duration, "Not started");
});

test("a requeued failed stage renders as queued", () => {
  const stages = stageViews(failedWorkflow({ status: "queued" }));
  assert.equal(stages.find((stage) => stage.name === "Develop")!.status, "queued");
});

test("a failed workflow offers retry and no cancel on both surfaces", () => {
  assert.deepEqual(availableRunActions(task(), failedWorkflow()), ["retry"]);
  assert.deepEqual(
    availableRunActions(task({ state: "executing" }), failedWorkflow({ status: "running" })),
    ["pause", "cancel"],
  );
  assert.deepEqual(
    availableRunActions(task({ state: "planning" }), failedWorkflow({ status: "paused" })),
    ["resume", "cancel"],
  );
  // Task-only run (no workflow) at its retry budget: nothing to retry, nothing to cancel.
  assert.deepEqual(availableRunActions(task({ retry_count: 2 }), null), []);
  assert.deepEqual(availableRunActions(task({ retry_count: 1 }), null), ["retry"]);
});

test("a workflow belonging to another task is never paired with the selected task", () => {
  assert.equal(workflowForTask(task({ id: "task-2" }), failedWorkflow()), null);
  assert.ok(workflowForTask(task(), failedWorkflow()));
  assert.equal(workflowForTask(null, failedWorkflow()), null);
});
