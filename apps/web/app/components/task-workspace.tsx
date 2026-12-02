"use client";

import { FormEvent, useState } from "react";
import type { RepoContextBundle } from "../lib/intelligence";
import {
  type ContributionTask,
  TERMINAL_TASK_STATES,
  type TaskDetail,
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
  retryingTaskId?: string | null;
  cancellingTaskId: string | null;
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
  onGeneratePlan: (taskId: string) => void;
  onExecuteTask?: (taskId: string) => void;
  onValidateTask?: (taskId: string) => void;
  onRetryTask?: (taskId: string) => void;
  onCancelTask: (taskId: string) => void;
  onRefreshTasks: () => void;
};

export default function TaskWorkspace({
  activeContext,
  tasks,
  activeTask,
  loadingList,
  creating,
  planningTaskId,
  executingTaskId,
  validatingTaskId,
  retryingTaskId,
  cancellingTaskId,
  error,
  onSelectTask,
  onCreateTask,
  onGeneratePlan,
  onExecuteTask,
  onValidateTask,
  onRetryTask,
  onCancelTask,
  onRefreshTasks,
}: TaskWorkspaceProps) {
  const [title, setTitle] = useState("");
  const [taskDescription, setTaskDescription] = useState("");
  const [allowedPathsInput, setAllowedPathsInput] = useState("");
  const [maxTokens, setMaxTokens] = useState(40000);
  const [maxWallSeconds, setMaxWallSeconds] = useState(600);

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

  const plan = activeTask?.execution_plan ?? null;
  const isTerminal = activeTask ? TERMINAL_TASK_STATES.has(activeTask.state) : false;
  const isPlanning = activeTask ? planningTaskId === activeTask.id : false;
  const isExecuting = activeTask ? executingTaskId === activeTask.id : false;
  const isValidating = activeTask ? validatingTaskId === activeTask.id : false;
  const isRetrying = activeTask ? retryingTaskId === activeTask.id : false;
  const isCancelling = activeTask ? cancellingTaskId === activeTask.id : false;
  const canExecute =
    Boolean(onExecuteTask) &&
    activeTask?.state === "awaiting_execution" &&
    plan?.recommended_action !== "reject";
  const canValidate =
    Boolean(onValidateTask) &&
    activeTask?.state === "validating";
  const canRetry =
    Boolean(onRetryTask) &&
    Boolean(
      activeTask &&
        (activeTask.state === "failed" || activeTask.state === "revision_requested") &&
        activeTask.retry_count < activeTask.budget.max_retries,
    );

  return (
    <section className="task-workspace" aria-labelledby="task-workspace-heading">
      <div className="saved-header">
        <div>
          <p className="eyebrow">STAGE 4 · BOUNDED TASK PLANNING</p>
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
                  className={isSelected ? "chip active" : "chip"}
                  onClick={() => onSelectTask(task.id)}
                >
                  {task.title.slice(0, 42)} · {task.state}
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
                {activeTask.retry_count}/{activeTask.budget.max_retries}
              </span>
            </div>
            <div className="card-actions">
              {!isTerminal && (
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
                  {isRetrying ? "Retrying…" : "Retry task"}
                </button>
              )}
              {!isTerminal && (
                <button
                  type="button"
                  className="remove-button"
                  disabled={isCancelling}
                  onClick={() => onCancelTask(activeTask.id)}
                >
                  {isCancelling ? "Cancelling…" : "Cancel task"}
                </button>
              )}
            </div>
          </div>

          {activeTask.patch_metadata && (
            <div className="context-box">
              <h4>
                Generated patch summary ({activeTask.patch_metadata.changed_files.length} file
                {activeTask.patch_metadata.changed_files.length === 1 ? "" : "s"}, +
                {activeTask.patch_metadata.added_lines} / -{activeTask.patch_metadata.deleted_lines})
              </h4>
              <p className="doc-meta">
                SHA-256: <code>{activeTask.patch_metadata.patch_sha256}</code> · Changed:{" "}
                {activeTask.patch_metadata.changed_files.join(", ")}
              </p>
              <pre className="untrusted-pre">{activeTask.patch_metadata.diff_text}</pre>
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
              <p>{activeTask.error_detail}</p>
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
            <div className="context-box">
              <h4>Audit trail ({activeTask.audit_events.length})</h4>
              <ul>
                {activeTask.audit_events.map((ev) => (
                  <li key={ev.id}>
                    <code>{ev.event_type}</code>
                    {ev.from_state || ev.to_state
                      ? ` (${ev.from_state ?? "start"} → ${ev.to_state ?? "same"})`
                      : ""}{" "}
                    · actor {ev.actor}
                  </li>
                ))}
              </ul>
            </div>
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
