/**
 * Single source of truth for how a contribution run (task + durable workflow) is
 * summarised in the UI. The Activity Center and the Task Workspace both render from
 * these helpers so they can never disagree about stages, retries, actions or duration.
 */
import type { ContributionTask, WorkflowDetail, WorkflowStageRun } from "./tasks";

export const PIPELINE_STAGES = [
  { name: "Discover", detail: "Find candidate repositories and issues", aliases: ["Discover", "discovery"] },
  { name: "Understand", detail: "Fetch repository files, README and context", aliases: ["Understand", "context"] },
  { name: "Qualify", detail: "Check issue fit, scope and eligibility", aliases: ["Qualify", "qualification"] },
  { name: "Plan", detail: "Analyze issue and prepare implementation plan", aliases: ["Plan", "planning", "analysis"] },
  { name: "Develop", detail: "Create changes in an isolated workspace", aliases: ["Develop", "execution"] },
  { name: "Test", detail: "Run checks and validate the patch", aliases: ["Test", "validation"] },
  { name: "Submit PR", detail: "Create branch, commit and open pull request", aliases: ["Submit PR", "pull_request", "pr_submission"] },
  { name: "Track", detail: "Monitor CI and maintainer review", aliases: ["Track contribution", "Track", "pr_status_sync", "review"] },
] as const;

/** Task states after which nothing will run again without an explicit retry. */
const FINISHED_TASK_STATES = new Set(["completed", "rejected", "cancelled", "expired", "failed"]);
/** Task states that can no longer be cancelled. */
const UNCANCELLABLE_TASK_STATES = new Set(["completed", "rejected", "cancelled", "expired", "failed"]);
const TERMINAL_WORKFLOW_STATES = new Set(["completed", "failed", "cancelled"]);

export type StageStatus = WorkflowStageRun["status"];

export type StageView = {
  name: string;
  detail: string;
  status: StageStatus;
  error: string | null;
  duration: string;
  run: WorkflowStageRun | null;
};

export type RunAction = "pause" | "resume" | "retry" | "cancel";

/** Only use a workflow that actually belongs to the task being shown. */
export function workflowForTask(
  task: Pick<ContributionTask, "id"> | null,
  workflow: WorkflowDetail | null,
): WorkflowDetail | null {
  if (!task || !workflow) return null;
  return workflow.task_id === task.id ? workflow : null;
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

function toMs(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = new Date(value).getTime();
  return Number.isFinite(parsed) ? parsed : null;
}

/** True when neither the task nor its workflow will make further progress on its own. */
export function isRunFinished(task: ContributionTask, workflow: WorkflowDetail | null): boolean {
  if (workflow) return TERMINAL_WORKFLOW_STATES.has(workflow.status);
  return FINISHED_TASK_STATES.has(task.state);
}

/** An "active pipeline" is one that is still progressing (or waiting on review/pause). */
export function isTaskActive(task: ContributionTask): boolean {
  return !FINISHED_TASK_STATES.has(task.state);
}

/**
 * Wall-clock duration of a run. Stops at the terminal timestamp for finished runs, so
 * a failed run's duration does not keep growing.
 */
export function runDurationSeconds(
  task: ContributionTask,
  workflow: WorkflowDetail | null,
  now: number = Date.now(),
): number | null {
  const start = toMs(workflow?.started_at) ?? toMs(task.started_at);
  if (start === null) return null;
  const finished = isRunFinished(task, workflow);
  const end = finished
    ? toMs(workflow?.ended_at) ?? toMs(task.ended_at) ?? toMs(workflow?.updated_at) ?? toMs(task.updated_at)
    : now;
  if (end === null) return null;
  const seconds = (end - start) / 1000;
  return seconds >= 0 ? seconds : null;
}

/** One retry counter for the whole run: the workflow's when it exists, else the task's. */
export function runRetries(
  task: ContributionTask,
  workflow: WorkflowDetail | null,
): { used: number; max: number } {
  if (workflow) return { used: workflow.retry_count, max: workflow.max_retries };
  return { used: task.retry_count, max: task.budget.max_retries };
}

function latestRun(workflow: WorkflowDetail | null, aliases: readonly string[]): WorkflowStageRun | null {
  if (!workflow) return null;
  const runs = workflow.stage_runs.filter((run) => aliases.includes(run.stage_name));
  if (!runs.length) return null;
  return runs.reduce((best, run) => (run.attempt >= best.attempt ? run : best));
}

/** The eight canonical stages, derived only from recorded workflow stage runs. */
export function stageViews(
  workflow: WorkflowDetail | null,
  now: number = Date.now(),
): StageView[] {
  return PIPELINE_STAGES.map((stage) => {
    const run = latestRun(workflow, stage.aliases);
    const isCurrent = workflow ? (stage.aliases as readonly string[]).includes(workflow.current_stage) : false;
    let status: StageStatus = run?.status ?? "queued";
    // A failed attempt that has already been requeued is waiting, not failed.
    if (run?.status === "failed" && workflow?.status === "queued" && isCurrent) status = "queued";
    if (!run && workflow?.status === "running" && isCurrent) status = "running";
    const start = toMs(run?.started_at);
    const end = toMs(run?.ended_at) ?? (status === "running" ? now : null);
    const seconds = start !== null && end !== null ? (end - start) / 1000 : null;
    return {
      name: stage.name,
      detail: stage.detail,
      status,
      error: run?.error_detail ?? null,
      duration: seconds !== null && seconds >= 0 ? formatDuration(seconds) : run ? "Duration unavailable" : "Not started",
      run,
    };
  });
}

export function completedStageCount(stages: StageView[]): number {
  return stages.filter((stage) => stage.status === "succeeded" || stage.status === "skipped").length;
}

/** The run controls both surfaces offer, in display order. */
export function availableRunActions(
  task: ContributionTask,
  workflow: WorkflowDetail | null,
): RunAction[] {
  const actions: RunAction[] = [];
  if (workflow) {
    if (workflow.status === "running" || workflow.status === "queued") actions.push("pause");
    if (workflow.status === "paused") actions.push("resume");
    if (workflow.status === "failed") actions.push("retry");
  } else if (
    (task.state === "failed" || task.state === "revision_requested") &&
    task.retry_count < task.budget.max_retries
  ) {
    actions.push("retry");
  }
  const workflowLive = !workflow || !TERMINAL_WORKFLOW_STATES.has(workflow.status);
  if (workflowLive && !UNCANCELLABLE_TASK_STATES.has(task.state)) actions.push("cancel");
  return actions;
}

export const RUN_ACTION_LABELS: Record<RunAction, string> = {
  pause: "Pause workflow",
  resume: "Resume workflow",
  retry: "Retry from failed stage",
  cancel: "Cancel run",
};
