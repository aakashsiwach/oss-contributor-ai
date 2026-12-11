"use client";

import { FormEvent, useEffect, useState } from "react";
import { isSafeHttpUrl } from "../lib/discovery";
import type { RepoContextBundle } from "../lib/intelligence";
import {
  RUN_ACTION_LABELS,
  availableRunActions,
  completedStageCount,
  runRetries,
  stageViews,
  workflowForTask,
} from "../lib/run-status";
import { TRACE_PAGE_SIZE, formatActor, isNoOpTransition, recentItems } from "../lib/trace";
import ErrorMessage from "./error-message";
import {
  type ContributionTask,
  TERMINAL_TASK_STATES,
  type TaskDetail,
  type WorkflowDetail,
} from "../lib/tasks";

export type TaskWorkspaceProps = {
  activeContext: RepoContextBundle | null;
  tasks: ContributionTask[];
  activeTask: TaskDetail | null;
  loadingList: boolean;
  creating: boolean;
  planningTaskId: string | null;
  executingTaskId?: string | null;
  validatingTaskId?: string | null;
  reviewingTaskId?: string | null;
  creatingPrTaskId?: string | null;
  syncingPrId?: string | null;
  deletingTaskId?: string | null;
  retryingTaskId?: string | null;
  cancellingTaskId: string | null;
  workflow?: WorkflowDetail | null;
  workflowBusy?: boolean;
  aiExecutionEnabled?: boolean;
  error: string;
  onSelectTask: (taskId: string) => void;
  onCreateTask: (input: {
    contextId: string;
    opportunityId: string | null;
    title: string;
    taskDescription: string;
    allowedPaths: string[];
    maxTokens: number;
    maxWallSeconds: number;
  }) => void;
  onGeneratePlan: (taskId: string, allowedPaths?: string[]) => void;
  onExecuteTask?: (taskId: string) => void;
  onValidateTask?: (taskId: string) => void;
  onApproveTask?: (
    taskId: string,
    input: {
      patchSha256: string;
      comment: string;
      waiveValidation: boolean;
      waiverReason: string;
    },
  ) => void;
  onRejectTask?: (taskId: string, comment: string) => void;
  onReviseTask?: (taskId: string, comment: string) => void;
  onCreatePullRequest?: (
    taskId: string,
    input: { title: string; body: string; branchName: string },
  ) => void;
  onSyncPullRequest?: (prId: string, taskId: string) => void;
  onDeleteTask?: (taskId: string) => void;
  /** Signed-in GitHub login, used to show "you" in the audit trail. */
  currentUserLogin?: string | null;
  onRetryTask?: (taskId: string) => void;
  onCancelTask: (taskId: string) => void;
  onStartWorkflow?: (taskId: string) => void;
  onRefreshWorkflow?: (taskId: string) => void;
  onPauseWorkflow?: (taskId: string) => void;
  onResumeWorkflow?: (taskId: string) => void;
  onRetryWorkflow?: (taskId: string) => void;
  onRefreshTasks: () => void;
};

function metadataRecord(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null;
}

function metadataStrings(value: unknown, limit = 8): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string").slice(0, limit)
    : [];
}

function WorkflowHandoffHistory({ workflow }: { workflow: WorkflowDetail }) {
  const runs = workflow.stage_runs.filter((run) =>
    metadataRecord(run.input_data.handoff) !== null,
  );
  if (runs.length === 0) return null;

  return (
    <div className="context-box" aria-label="Execution handoff history">
      <h4>Execution handoffs ({runs.length})</h4>
      <ul>
        {runs.map((run) => {
          const handoff = metadataRecord(run.input_data.handoff);
          const lease = metadataRecord(run.input_data.writer_lease);
          const completion = metadataRecord(run.evidence.handoff_completion);
          const allowedPaths = metadataStrings(handoff?.allowed_paths, 5);
          const changedFiles = metadataStrings(completion?.changed_files, 8);
          const commands = metadataStrings(completion?.commands_executed, 5);
          const exitCodes = Array.isArray(completion?.exit_codes)
            ? completion.exit_codes.slice(0, 5).map((code) =>
                typeof code === "number" ? String(code) : "n/a",
              )
            : [];
          return (
            <li key={run.id}>
              <strong>{run.stage_name}</strong> · attempt {run.attempt} · executor{" "}
              <code>{typeof handoff?.executor === "string" ? handoff.executor : "legacy"}</code>
              {typeof handoff?.handoff_reason === "string"
                ? <> · reason <code>{handoff.handoff_reason}</code></>
                : null}
              {typeof handoff?.handoff_id === "string"
                ? <> · handoff <code>{handoff.handoff_id.slice(0, 12)}</code></>
                : null}
              {typeof lease?.worker_id === "string"
                ? <> · worker <code>{lease.worker_id.slice(0, 12)}</code></>
                : null}
              {typeof lease?.leased_until === "string"
                ? <> · lease until <code>{lease.leased_until.slice(0, 16)}</code></>
                : null}
              {allowedPaths.length > 0
                ? <div className="doc-meta">Allowed paths: {allowedPaths.join(", ")}</div>
                : null}
              {completion ? (
                <div className="doc-meta">
                  Completion: <strong>{String(completion.status ?? "recorded")}</strong>
                  {typeof completion.patch_sha256 === "string"
                    ? <> · patch <code>{completion.patch_sha256.slice(0, 12)}</code></>
                    : null}
                  {changedFiles.length > 0
                    ? <p>Changed files: {changedFiles.join(", ")}</p>
                    : null}
                  {commands.length > 0
                    ? <p>Checks: {commands.map((command, index) =>
                        `${command} (exit ${exitCodes[index] ?? "n/a"})`,
                      ).join(" · ")}</p>
                    : null}
                  {typeof completion.failure_code === "string"
                    ? <p>Failure code: <code>{completion.failure_code}</code></p>
                    : null}
                  {metadataStrings(completion.limitations, 3).length > 0
                    ? <p>Limitations: {metadataStrings(completion.limitations, 3).join(" · ")}</p>
                    : null}
                </div>
              ) : (
                <div className="doc-meta">
                  {allowedPaths.length === 0
                    ? "No file scope was attached to this stage handoff."
                    : "Handoff scope recorded."}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function WorkflowFlow({ workflow }: { workflow: WorkflowDetail }) {
  const stages = stageViews(workflow);
  const completed = completedStageCount(stages);
  const active = stages.find((stage) => stage.status === "running");
  const failed = stages.find((stage) => stage.status === "failed");
  const headline = workflow.status === "running"
    ? (active ? `Running · ${active.name}` : `Running · ${workflow.current_stage}`)
    : workflow.status === "queued" ? "Queued · waiting for a worker"
      : workflow.status === "paused" ? "Paused"
        : workflow.status === "completed" ? "Completed"
          : workflow.status === "failed" ? `Failed${failed ? ` at ${failed.name}` : ""}`
            : "Cancelled";

  return (
    <div className="workflow-flow" role="region" aria-label="Live contribution workflow">
      <div className="workflow-flow-heading">
        <div>
          <span className="workflow-flow-kicker">LIVE EXECUTION GRAPH</span>
          <h4>{headline}</h4>
          <p>{completed} of {stages.length} stages completed · refreshed from workflow stage records</p>
        </div>
        <span className={`workflow-live-state ${workflow.status}`}>
          <i aria-hidden="true" />{workflow.status}
        </span>
      </div>
      <div className="workflow-flow-scroll" tabIndex={0} aria-label="Workflow stages">
        <div className="workflow-flow-track">
          {stages.map((stage, index) => (
            <div className="workflow-flow-step-wrap" key={stage.name}>
              <div className={`workflow-flow-step ${stage.status}`} aria-current={stage.status === "running" ? "step" : undefined}>
                <span className="workflow-flow-node">
                  {stage.status === "succeeded" || stage.status === "skipped" ? "✓"
                    : stage.status === "failed" ? "!" : index + 1}
                </span>
                <strong>{stage.name}</strong>
                <small>{stage.status.replace("_", " ")}</small>
                <span className="workflow-flow-duration">{stage.duration}</span>
                {stage.error ? <span className="workflow-flow-error" title={stage.error}>Stage error</span> : null}
              </div>
              {index < stages.length - 1 ? (
                <div className={`workflow-flow-link ${stage.status === "succeeded" || stage.status === "skipped" ? "done" : ""}`}>
                  <span />
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </div>
      {workflow.last_error ? <p className="workflow-flow-last-error" role="alert"><ErrorMessage error={workflow.last_error} /></p> : null}
      <p className="workflow-flow-footnote">Stage status is based on recorded execution data. Queued stages are not shown as running.</p>
      <WorkflowHandoffHistory workflow={workflow} />
    </div>
  );
}

function AuditTrail({
  events,
  currentUserLogin,
}: {
  events: TaskDetail["audit_events"];
  currentUserLogin?: string | null;
}) {
  const [expanded, setExpanded] = useState(false);
  const [showNoOps, setShowNoOps] = useState(false);
  const meaningful = showNoOps ? events : events.filter((event) => !isNoOpTransition(event));
  const hidden = events.length - meaningful.length;
  const visible = recentItems(meaningful, expanded).slice().reverse();
  return (
    <div className="context-box">
      <h4>Audit trail ({meaningful.length})</h4>
      <ul>
        {visible.map((ev) => (
          <li key={ev.id}>
            <code>{ev.event_type}</code>
            {ev.from_state || ev.to_state
              ? ` (${ev.from_state ?? "start"} → ${ev.to_state ?? "same"})`
              : ""}{" "}
            · by {formatActor(ev, currentUserLogin)}
          </li>
        ))}
      </ul>
      <div className="trace-controls">
        {meaningful.length > TRACE_PAGE_SIZE ? (
          <button type="button" className="link-button" onClick={() => setExpanded((value) => !value)}>
            {expanded ? `Show latest ${TRACE_PAGE_SIZE}` : `Show all ${meaningful.length} events`}
          </button>
        ) : null}
        {hidden > 0 || showNoOps ? (
          <button type="button" className="link-button" onClick={() => setShowNoOps((value) => !value)}>
            {showNoOps ? "Hide repeated status updates" : `Show ${hidden} repeated status update${hidden === 1 ? "" : "s"}`}
          </button>
        ) : null}
      </div>
    </div>
  );
}

export default function TaskWorkspace({
  activeContext,
  tasks,
  activeTask,
  loadingList,
  creating,
  planningTaskId,
  executingTaskId,
  validatingTaskId,
  reviewingTaskId,
  creatingPrTaskId,
  syncingPrId,
  deletingTaskId,
  retryingTaskId,
  cancellingTaskId,
  workflow: workflowProp,
  workflowBusy = false,
  aiExecutionEnabled = true,
  error,
  onSelectTask,
  onCreateTask,
  onGeneratePlan,
  onExecuteTask,
  onValidateTask,
  onApproveTask,
  onRejectTask,
  onReviseTask,
  onCreatePullRequest,
  onSyncPullRequest,
  onDeleteTask,
  currentUserLogin,
  onRetryTask,
  onCancelTask,
  onStartWorkflow,
  onRefreshWorkflow,
  onPauseWorkflow,
  onResumeWorkflow,
  onRetryWorkflow,
  onRefreshTasks,
}: TaskWorkspaceProps) {
  const [title, setTitle] = useState("");
  const [taskDescription, setTaskDescription] = useState("");
  const [allowedPathsInput, setAllowedPathsInput] = useState("");
  const [replanAllowedPathsInput, setReplanAllowedPathsInput] = useState("");
  const [maxTokens, setMaxTokens] = useState(40000);
  const [maxWallSeconds, setMaxWallSeconds] = useState(600);
  const [reviewComment, setReviewComment] = useState("");
  const [waiveValidation, setWaiveValidation] = useState(false);
  const [waiverReason, setWaiverReason] = useState("");
  const [prTitle, setPrTitle] = useState("");
  const [prBranch, setPrBranch] = useState("");
  const [prBody, setPrBody] = useState("");
  const [prConfirmed, setPrConfirmed] = useState(false);

  useEffect(() => {
    setWaiveValidation(false);
    setWaiverReason("");
    setReviewComment("");
    setPrConfirmed(false);
    setReplanAllowedPathsInput(activeTask?.scope_controls.allowed_paths.join(", ") ?? "");
    if (activeTask) {
      setPrTitle(activeTask.title.slice(0, 180));
      setPrBranch(`oss-ai/task-${activeTask.id.slice(0, 8)}`);
      setPrBody("");
    }
  }, [activeTask]);

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!activeContext) {
      return;
    }
    const cleanedTitle = title.trim();
    if (!cleanedTitle) {
      return;
    }
    const allowedPaths = allowedPathsInput
      .split(",")
      .map((entry) => entry.trim())
      .filter(Boolean);
    onCreateTask({
      contextId: activeContext.id,
      opportunityId: activeContext.opportunity_id,
      title: cleanedTitle,
      taskDescription: taskDescription.trim(),
      allowedPaths,
      maxTokens,
      maxWallSeconds,
    });
    setTitle("");
    setTaskDescription("");
    setAllowedPathsInput("");
  }

  const workflow = workflowForTask(activeTask, workflowProp ?? null);
  const runActions = activeTask ? availableRunActions(activeTask, workflow) : [];
  const workflowUnavailableMessage = "End-to-end AI workflows are disabled because the server is in FREE_MODE. Enable AI_MODE and configure a provider before starting, resuming, or retrying this pipeline.";
  const retries = activeTask ? runRetries(activeTask, workflow) : null;
  const plan = activeTask?.execution_plan ?? null;
  const isTerminal = activeTask ? TERMINAL_TASK_STATES.has(activeTask.state) : false;
  const isPlanning = activeTask ? planningTaskId === activeTask.id : false;
  const isExecuting = activeTask ? executingTaskId === activeTask.id : false;
  const isValidating = activeTask ? validatingTaskId === activeTask.id : false;
  const isReviewing = activeTask ? reviewingTaskId === activeTask.id : false;
  const isCreatingPr = activeTask ? creatingPrTaskId === activeTask.id : false;
  const isDeleting = activeTask ? deletingTaskId === activeTask.id : false;
  const isRetrying = activeTask ? retryingTaskId === activeTask.id : false;
  const isCancelling = activeTask ? cancellingTaskId === activeTask.id : false;
  const hasBlockingSecurityFindings = Boolean(
    activeTask?.validation_results &&
      (activeTask.validation_results.secret_findings.length > 0 ||
        activeTask.validation_results.scope_findings.length > 0),
  );
  const validationPassed = activeTask?.validation_results?.overall_status === "passed";
  const canExecute =
    Boolean(onExecuteTask) &&
    !workflow &&
    activeTask?.state === "awaiting_execution" &&
    plan?.recommended_action !== "reject";
  const canValidate =
    Boolean(onValidateTask) &&
    !workflow &&
    activeTask?.state === "validating";
  const canRetry = Boolean(onRetryTask) && !workflow && runActions.includes("retry");
  const canCancel = runActions.includes("cancel");
  const replanAllowedPaths = replanAllowedPathsInput
    .split(",")
    .map((entry) => entry.trim())
    .filter(Boolean);

  return (
    <section id="tasks" className="task-workspace" aria-labelledby="task-workspace-heading">
      <div className="saved-header task-heading-row">
        <div>
          <p className="eyebrow">TASKS & PRS · TASK PLANNING</p>
          <h3 id="task-workspace-heading">AI task plans & scope controls</h3>
        </div>
        <button
          type="button"
          className="apply-filter-button"
          disabled={loadingList}
          onClick={onRefreshTasks}
        >
          {loadingList ? "Refreshing…" : "Refresh tasks"}
        </button>
      </div>

      {activeContext ? (
        <form className="task-create-form" onSubmit={handleSubmit}>
          <p className="context-hint">
            Target context: <strong>{activeContext.repository_full_name}</strong> @{" "}
            <code>{activeContext.commit_sha.slice(0, 7)}</code>
          </p>
          <div className="task-form-grid">
            <div className="task-field">
              <label htmlFor="task-title-input">Task title</label>
              <input
                id="task-title-input"
                type="text"
                required
                minLength={2}
                maxLength={500}
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Fix empty query validation bug in filter parser"
              />
            </div>
            <div className="task-field">
              <label htmlFor="task-paths-input">Allowed file paths (comma-separated)</label>
              <input
                id="task-paths-input"
                type="text"
                value={allowedPathsInput}
                onChange={(e) => setAllowedPathsInput(e.target.value)}
                placeholder="src/index.ts, tests/index.test.ts"
              />
            </div>
          </div>
          <div className="task-field">
            <label htmlFor="task-desc-input">Problem description / reproduction notes</label>
            <textarea
              id="task-desc-input"
              rows={2}
              maxLength={4000}
              value={taskDescription}
              onChange={(e) => setTaskDescription(e.target.value)}
              placeholder="Describe the exact issue scope and acceptance criteria."
            />
          </div>
          <details className="advanced-details advanced-limits">
            <summary>Advanced limits</summary>
          <div className="task-budget-row">
            <label>
              Max tokens
              <input
                type="number"
                min={1000}
                max={500000}
                step={1000}
                value={maxTokens}
                onChange={(e) => setMaxTokens(Number(e.target.value) || 40000)}
              />
            </label>
            <label>
              Timeout (s)
              <input
                type="number"
                min={30}
                max={3600}
                step={30}
                value={maxWallSeconds}
                onChange={(e) => setMaxWallSeconds(Number(e.target.value) || 600)}
              />
            </label>
          </div>
          </details>
          <div className="task-budget-row">
            <span className="field-hint">
              Budget: {maxTokens.toLocaleString()} tokens · {Math.round(maxWallSeconds / 60)} min timeout
            </span>
            <button
              type="submit"
              className="search-button"
              disabled={creating || !title.trim()}
            >
              {creating ? "Creating task…" : "Create bounded task"}
            </button>
          </div>
        </form>
      ) : (
        <p className="panel-empty">
          Inspect a repository context in Stage 2 above before creating a bounded Stage 4 task.
        </p>
      )}

      {error && (
        <div className="state-banner error" role="alert">
          <p>{error}</p>
        </div>
      )}

      {tasks.length > 0 && (
        <div className="context-selector" role="list" aria-label="Contribution tasks">
          {tasks.map((task) => {
            const isSelected = activeTask?.id === task.id;
            return (
              <div key={task.id} className="context-chip-wrap" role="listitem">
                <button
                  type="button"
                  className={isSelected ? "chip active task-chip" : "chip task-chip"}
                  title={`${task.title} · ${task.state.replaceAll("_", " ")}`}
                  aria-pressed={isSelected}
                  onClick={() => onSelectTask(task.id)}
                >
                  <span className="task-chip-title">{task.title}</span>
                  <span className="task-chip-state">{task.state.replaceAll("_", " ")}</span>
                </button>
              </div>
            );
          })}
        </div>
      )}

      {activeTask ? (
        <div className="task-detail-card">
          <div className="context-meta-bar">
            <div>
              <strong>{activeTask.title}</strong>
              <span className="commit-pill">
                State: <strong>{activeTask.state}</strong> · SHA{" "}
                <code>{activeTask.pinned_commit_sha.slice(0, 7)}</code> · Tokens{" "}
                {activeTask.budget.used_tokens.toLocaleString()}/
                {activeTask.budget.max_tokens.toLocaleString()} · Time{" "}
                {activeTask.budget.used_seconds}/{activeTask.budget.max_wall_seconds}s · Retries{" "}
                {retries?.used ?? 0}/{retries?.max ?? 0}
              </span>
            </div>
            <div className="card-actions">
              {!workflow && activeTask.state === "created" && (
                <button
                  type="button"
                  className="search-button"
                  disabled={workflowBusy || !onStartWorkflow || !aiExecutionEnabled}
                  onClick={() => onStartWorkflow?.(activeTask.id)}
                >
                  {workflowBusy ? "Starting workflow…" : "Start end-to-end contribution"}
                </button>
              )}
              {!aiExecutionEnabled ? (
                <p className="hint" role="status">{workflowUnavailableMessage}</p>
              ) : null}
              {workflow && (
                <>
                  <button
                    type="button"
                    className="apply-filter-button"
                    disabled={workflowBusy || !onRefreshWorkflow}
                    onClick={() => onRefreshWorkflow?.(activeTask.id)}
                  >
                    Refresh workflow
                  </button>
                  {runActions.includes("retry") && onRetryWorkflow ? (
                    <button
                      type="button"
                      className="save-button"
                      disabled={workflowBusy || !aiExecutionEnabled}
                      onClick={() => onRetryWorkflow(activeTask.id)}
                    >
                      {workflowBusy ? "Retrying…" : RUN_ACTION_LABELS.retry}
                    </button>
                  ) : null}
                  {runActions.includes("resume") ? (
                    <button
                      type="button"
                      className="save-button"
                      disabled={workflowBusy || !onResumeWorkflow || !aiExecutionEnabled}
                      onClick={() => onResumeWorkflow?.(activeTask.id)}
                    >
                      {workflowBusy ? "Resuming…" : RUN_ACTION_LABELS.resume}
                    </button>
                  ) : null}
                  {runActions.includes("pause") ? (
                    <button
                      type="button"
                      className="apply-filter-button"
                      disabled={workflowBusy || !onPauseWorkflow}
                      onClick={() => onPauseWorkflow?.(activeTask.id)}
                    >
                      {workflowBusy ? "Pausing…" : RUN_ACTION_LABELS.pause}
                    </button>
                  ) : null}
                </>
              )}
              {!workflow && !isTerminal && (
                <button
                  type="button"
                  className="save-button"
                  disabled={isPlanning}
                  onClick={() => onGeneratePlan(activeTask.id)}
                >
                  {isPlanning ? "Generating plan…" : plan ? "Regenerate plan" : "Generate AI plan"}
                </button>
              )}
              {canExecute && (
                <button
                  type="button"
                  className="save-button"
                  disabled={isExecuting}
                  onClick={() => onExecuteTask?.(activeTask.id)}
                >
                  {isExecuting ? "Running agent…" : "Run coding agent"}
                </button>
              )}
              {canValidate && (
                <button
                  type="button"
                  className="save-button"
                  disabled={isValidating}
                  onClick={() => onValidateTask?.(activeTask.id)}
                >
                  {isValidating ? "Validating in sandbox…" : "Run Stage 5 validation"}
                </button>
              )}
              {canRetry && (
                <button
                  type="button"
                  className="apply-filter-button"
                  disabled={isRetrying}
                  onClick={() => onRetryTask?.(activeTask.id)}
                >
                  {isRetrying ? "Retrying…" : RUN_ACTION_LABELS.retry}
                </button>
              )}
              {canCancel && (
                <button
                  type="button"
                  className="remove-button"
                  disabled={isCancelling}
                  onClick={() => onCancelTask(activeTask.id)}
                >
                  {isCancelling ? "Cancelling…" : RUN_ACTION_LABELS.cancel}
                </button>
              )}
              {isTerminal && onDeleteTask && (
                <button
                  type="button"
                  className="remove-button"
                  disabled={isDeleting}
                  onClick={() => onDeleteTask(activeTask.id)}
                >
                  {isDeleting ? "Deleting…" : "Delete task"}
                </button>
              )}
            </div>
          </div>

          {!isTerminal && (
            <details className="advanced-details task-replan-scope">
              <summary>Re-plan with explicit file scope</summary>
              <p className="doc-meta">
                Enter repository-relative paths (comma-separated) that the planner may inspect and
                change. Use paths from the pinned repository commit; no files outside this scope
                are eligible for the coding stage. Pause an actively running workflow before changing its plan.
              </p>
              <div className="task-field">
                <label htmlFor="task-replan-paths-input">Allowed file paths (up to 25)</label>
                <input
                  id="task-replan-paths-input"
                  type="text"
                  value={replanAllowedPathsInput}
                  onChange={(event) => setReplanAllowedPathsInput(event.target.value)}
                  placeholder="src/module.rs, tests/module.rs"
                />
              </div>
              <button
                type="button"
                className="save-button"
                disabled={isPlanning || workflow?.status === "running" || replanAllowedPaths.length === 0 || replanAllowedPaths.length > 25}
                onClick={() => onGeneratePlan(activeTask.id, replanAllowedPaths)}
              >
                {isPlanning ? "Generating plan…" : "Generate plan with these paths"}
              </button>
            </details>
          )}

          {workflow && (
            <div className="context-box" role="region" aria-label="Durable contribution workflow">
              <h4>
                End-to-end workflow · <strong>{workflow.status}</strong> · {workflow.current_stage}
              </h4>
              <p className="doc-meta">
                Policy: <strong>{workflow.autonomy_policy === "autonomous_pr_submission"
                  ? "Autonomous PR submission (never merge)"
                  : "Review before PR submission"}</strong>
                {" "}· Correlation ID <code>{workflow.correlation_id.slice(0, 12)}</code>
              </p>
              <WorkflowFlow workflow={workflow} />
              {workflow.status === "completed" ? (
                <p className="hint">All eight stages completed. The pull request remains under maintainer control and was not merged by the platform.</p>
              ) : null}
            </div>
          )}

          {activeTask.patch_metadata && (
            <div className="context-box">
              <h4>
                Generated patch diff review ({activeTask.patch_metadata.changed_files.length} file
                {activeTask.patch_metadata.changed_files.length === 1 ? "" : "s"}, +
                {activeTask.patch_metadata.added_lines} / -{activeTask.patch_metadata.deleted_lines})
              </h4>
              <p className="doc-meta">
                SHA-256: <code>{activeTask.patch_metadata.patch_sha256}</code> · Changed:{" "}
                {activeTask.patch_metadata.changed_files.join(", ")}
              </p>
              <div className="diff-viewer" role="region" aria-label="Patch diff">
                {activeTask.patch_metadata.diff_text.split("\n").map((line, lineIdx) => {
                  const lineClass = line.startsWith("+") && !line.startsWith("+++")
                    ? "diff-line diff-add"
                    : line.startsWith("-") && !line.startsWith("---")
                      ? "diff-line diff-del"
                      : line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")
                        ? "diff-line diff-meta"
                        : "diff-line";
                  return (
                    <div key={`${lineIdx}-${line.slice(0, 20)}`} className={lineClass}>
                      <span className="diff-num">{lineIdx + 1}</span>
                      <span>{line}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {activeTask.state === "awaiting_review" && activeTask.patch_metadata && onApproveTask && (
            <div className="context-box" role="region" aria-label="Stage 6 human approval">
              <h4>Stage 6 · Human review & explicit approval gate</h4>
              <p className="doc-meta">
                Approval binds strictly to patch SHA-256{" "}
                <code>{activeTask.patch_metadata.patch_sha256.slice(0, 16)}…</code>. No GitHub
                write action can execute until an explicit decision is recorded.
              </p>
              {!validationPassed && !hasBlockingSecurityFindings && (
                <div style={{ marginBottom: "0.5rem" }}>
                  <label>
                    <input
                      type="checkbox"
                      checked={waiveValidation}
                      onChange={(e) => setWaiveValidation(e.target.checked)}
                    />{" "}
                    Waive incomplete/failed validation with justification
                  </label>
                  {waiveValidation && (
                    <input
                      type="text"
                      value={waiverReason}
                      onChange={(e) => setWaiverReason(e.target.value)}
                      placeholder="Mandatory justification for waiving validation"
                      style={{ marginTop: "0.35rem", width: "100%" }}
                    />
                  )}
                </div>
              )}
              <div className="task-field">
                <label htmlFor="review-comment-input">Reviewer notes</label>
                <textarea
                  id="review-comment-input"
                  rows={2}
                  value={reviewComment}
                  onChange={(e) => setReviewComment(e.target.value)}
                  placeholder="Document verified test evidence, limitations, or requested revisions."
                />
              </div>
              <div className="card-actions" style={{ marginTop: "0.5rem" }}>
                <button
                  type="button"
                  className="save-button"
                  disabled={
                    isReviewing ||
                    hasBlockingSecurityFindings ||
                    (!validationPassed && (!waiveValidation || !waiverReason.trim()))
                  }
                  onClick={() =>
                    onApproveTask(activeTask.id, {
                      patchSha256: activeTask.patch_metadata!.patch_sha256,
                      comment: reviewComment.trim(),
                      waiveValidation,
                      waiverReason: waiverReason.trim(),
                    })
                  }
                >
                  {isReviewing ? "Recording…" : "Approve exact patch"}
                </button>
                {onReviseTask && (
                  <button
                    type="button"
                    className="apply-filter-button"
                    disabled={isReviewing || !reviewComment.trim()}
                    onClick={() => onReviseTask(activeTask.id, reviewComment.trim())}
                  >
                    Request revision
                  </button>
                )}
                {onRejectTask && (
                  <button
                    type="button"
                    className="remove-button"
                    disabled={isReviewing || !reviewComment.trim()}
                    onClick={() => onRejectTask(activeTask.id, reviewComment.trim())}
                  >
                    Reject patch
                  </button>
                )}
              </div>
            </div>
          )}

          {activeTask.state === "approved" && !activeTask.pull_request && onCreatePullRequest && (
            <div className="context-box" role="region" aria-label="Stage 7 draft PR confirmation">
              <h4>Stage 7 · Submit this task&apos;s single draft pull request</h4>
              <p className="doc-meta">
                This write action forks <strong>{activeTask.repository_full_name}</strong>, commits
                the approved patch to branch <code>{prBranch}</code>, and opens a{" "}
                <strong>draft</strong> pull request (auto-merge is disabled).
              </p>
              <div className="task-form-grid">
                <div className="task-field">
                  <label htmlFor="pr-title-input">Draft PR title</label>
                  <input
                    id="pr-title-input"
                    type="text"
                    value={prTitle}
                    onChange={(e) => setPrTitle(e.target.value)}
                  />
                </div>
                <div className="task-field">
                  <label htmlFor="pr-branch-input">Branch name</label>
                  <input
                    id="pr-branch-input"
                    type="text"
                    value={prBranch}
                    onChange={(e) => setPrBranch(e.target.value)}
                  />
                </div>
              </div>
              <div className="task-field">
                <label htmlFor="pr-body-input">PR description override (optional)</label>
                <textarea
                  id="pr-body-input"
                  rows={2}
                  value={prBody}
                  onChange={(e) => setPrBody(e.target.value)}
                  placeholder="Leave blank to generate summary + issue link + verification evidence."
                />
              </div>
              <div className="card-actions" style={{ marginTop: "0.5rem" }}>
                <label>
                  <input
                    type="checkbox"
                    checked={prConfirmed}
                    onChange={(e) => setPrConfirmed(e.target.checked)}
                  />{" "}
                  Confirm opening draft PR on GitHub for approved patch
                </label>
                <button
                  type="button"
                  className="save-button"
                  disabled={isCreatingPr || !prConfirmed || prTitle.trim().length < 3}
                  onClick={() =>
                    onCreatePullRequest(activeTask.id, {
                      title: prTitle.trim(),
                      body: prBody.trim(),
                      branchName: prBranch.trim(),
                    })
                  }
                >
                  {isCreatingPr ? "Creating the single draft PR…" : "Create single draft PR"}
                </button>
              </div>
            </div>
          )}

          {activeTask.pull_request && (
            <div className="context-box" role="region" aria-label="Submitted draft pull request">
              <h4>
                Stage 7 · Pull Request #{activeTask.pull_request.pr_number}{" "}
                {activeTask.pull_request.draft ? "(Draft)" : ""}
              </h4>
              <p className="doc-meta">
                State: <strong>{activeTask.pull_request.pr_state}</strong> · CI:{" "}
                <strong>{activeTask.pull_request.ci_status}</strong> · Maintainer:{" "}
                <strong>{activeTask.pull_request.maintainer_outcome}</strong> · Branch{" "}
                <code>
                  {activeTask.pull_request.fork_full_name}:{activeTask.pull_request.branch_name}
                </code>
              </p>
              <div className="card-actions">
                {isSafeHttpUrl(activeTask.pull_request.pr_url) && (
                  <a
                    href={activeTask.pull_request.pr_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="apply-filter-button"
                  >
                    View PR on GitHub
                  </a>
                )}
                {onSyncPullRequest && (
                  <button
                    type="button"
                    className="save-button"
                    disabled={syncingPrId === activeTask.pull_request.id}
                    onClick={() =>
                      onSyncPullRequest(activeTask.pull_request!.id, activeTask.id)
                    }
                  >
                    {syncingPrId === activeTask.pull_request.id
                      ? "Syncing…"
                      : "Sync PR & CI status"}
                  </button>
                )}
              </div>
            </div>
          )}

          {(activeTask.approvals?.length ?? 0) > 0 && (
            <div className="context-box">
              <h4>Human approval history ({activeTask.approvals?.length})</h4>
              <ul>
                {activeTask.approvals?.map((ap) => (
                  <li key={ap.id}>
                    <strong>{ap.decision}</strong> by {ap.actor}
                    {ap.patch_sha256 ? ` · SHA ${ap.patch_sha256.slice(0, 12)}` : ""}
                    {ap.comment ? ` — ${ap.comment}` : ""}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {activeTask.validation_results && (
            <div className="context-box">
              <h4>
                Stage 5 validation report:{" "}
                <strong>{activeTask.validation_results.overall_status}</strong>
              </h4>
              <p className="doc-meta">
                Workspace cleanup verified:{" "}
                <strong>{activeTask.validation_results.cleanup_verified ? "yes" : "no"}</strong> ·
                CPU {activeTask.validation_results.resource_usage.cpu_ms}ms · Peak RAM{" "}
                {activeTask.validation_results.resource_usage.peak_memory_mb}MB · Disk{" "}
                {activeTask.validation_results.resource_usage.disk_mb}MB
              </p>
              {activeTask.validation_results.blocking_issues.length > 0 && (
                <div className="state-banner error" role="alert">
                  <p>{activeTask.validation_results.blocking_issues.join(" · ")}</p>
                </div>
              )}
              {activeTask.validation_results.checks.length > 0 && (
                <ul>
                  {activeTask.validation_results.checks.map((chk) => (
                    <li key={`${chk.command}-${chk.status}`}>
                      <code>{chk.command}</code> — <strong>{chk.status}</strong> (exit{" "}
                      {chk.exit_code ?? "n/a"}, pass {chk.passed_count} / fail{" "}
                      {chk.failed_count} / skip {chk.skipped_count}, {chk.duration_ms}ms)
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {activeTask.error_detail && (
            <div className="state-banner warning" role="status">
              <p><ErrorMessage error={activeTask.error_detail} /></p>
            </div>
          )}

          {plan ? (
            <div className="stack-grid">
              <div className="context-box">
                <h4>
                  Plan recommendation:{" "}
                  <strong>{plan.recommended_action}</strong> ({plan.estimated_complexity},{" "}
                  {plan.planner_provider})
                </h4>
                <p>{plan.problem_statement}</p>
                <h5>Confirmed facts</h5>
                <ul>
                  {plan.confirmed_facts.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
                <h5>Assumptions (unverified)</h5>
                <ul>
                  {plan.assumptions.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>

              <div className="context-box">
                <h4>Scope & validation policy</h4>
                <p>
                  <strong>Allowed files:</strong>{" "}
                  {plan.files_likely_to_change.length > 0
                    ? plan.files_likely_to_change.join(", ")
                    : "None narrowed yet"}
                </p>
                <p>
                  <strong>Protected paths:</strong>{" "}
                  {plan.files_must_not_change.join(", ")}
                </p>
                <p>
                  <strong>Validation commands:</strong>{" "}
                  {plan.validation_commands.length > 0
                    ? plan.validation_commands.join(" · ")
                    : "None detected"}
                </p>
                <h5>Acceptance criteria</h5>
                <ul>
                  {plan.acceptance_criteria.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
                {plan.risks.length > 0 && (
                  <>
                    <h5>Risks</h5>
                    <ul>
                      {plan.risks.map((risk) => (
                        <li key={risk}>{risk}</li>
                      ))}
                    </ul>
                  </>
                )}
              </div>
            </div>
          ) : (
            <p className="panel-empty">
              No execution plan generated yet. Click <strong>Generate AI plan</strong> to re-check
              issue qualification, verify scope, and produce a structured plan.
            </p>
          )}

          {activeTask.audit_events.length > 0 && (
            <AuditTrail events={activeTask.audit_events} currentUserLogin={currentUserLogin} />
          )}
        </div>
      ) : (
        <p className="panel-empty">
          No Stage 4 contribution tasks persisted yet. Create one from an inspected context above.
        </p>
      )}
    </section>
  );
}
