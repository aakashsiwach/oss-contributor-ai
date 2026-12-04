"use client";

import type { ContributionTask, BackgroundJob, TaskDetail, WorkflowDetail } from "../lib/tasks";

type Props = {
  tasks: ContributionTask[];
  jobs: BackgroundJob[];
  activeTask: TaskDetail | null;
  workflow: WorkflowDetail | null;
  onSelectTask: (id: string) => void;
  onRefresh: () => void;
};

const stages = [
  { name: "Discover", detail: "Find candidate repositories and issues", aliases: ["Discover", "discovery"] },
  { name: "Understand", detail: "Fetch repository files, README and context", aliases: ["Understand", "context"] },
  { name: "Qualify", detail: "Check issue fit, scope and eligibility", aliases: ["Qualify", "qualification"] },
  { name: "Plan", detail: "Analyze issue and prepare implementation plan", aliases: ["Plan", "planning", "analysis"] },
  { name: "Develop", detail: "Create changes in an isolated workspace", aliases: ["Develop", "execution"] },
  { name: "Test", detail: "Run checks and validate the patch", aliases: ["Test", "validation"] },
  { name: "Submit PR", detail: "Create branch, commit and open pull request", aliases: ["Submit PR", "pull_request", "pr_submission"] },
  { name: "Track", detail: "Monitor CI and maintainer review", aliases: ["Track contribution", "Track", "pr_status_sync", "review"] },
] as const;

const taskStage: Record<string, number> = {
  created: 0, qualifying: 2, context_building: 1, analyzing: 3, planning: 3,
  awaiting_execution: 4, executing: 4, validating: 5, awaiting_review: 7,
  approved: 7, revision_requested: 4, rejected: 7, completed: 7,
  failed: 0, cancelled: 0, expired: 0,
};

function statusForTask(state: string) {
  if (["failed", "rejected", "cancelled", "expired"].includes(state)) return "failed";
  if (["completed", "approved"].includes(state)) return "done";
  if (["awaiting_review", "revision_requested"].includes(state)) return "review";
  if (["created", "awaiting_execution"].includes(state)) return "queued";
  return "running";
}

function workflowStages(workflow: WorkflowDetail | null, task: ContributionTask | null) {
  const currentIndex = task ? taskStage[task.state] ?? 0 : 0;
  return stages.map((stage, index) => {
    const run = workflow?.stage_runs.slice().reverse().find((item) => stage.aliases.includes(item.stage_name as never));
    let status = run?.status ?? "queued";
    if (!run && workflow?.status === "running" && stage.aliases.includes(workflow.current_stage as never)) status = "running";
    if (!workflow && task) {
      if (index < currentIndex) status = "succeeded";
      else if (index === currentIndex && !["completed", "failed", "cancelled", "expired"].includes(task.state)) status = "running";
    }
    if (task?.state === "completed" && !run) status = "queued";
    return { ...stage, status, error: run?.error_detail ?? null };
  });
}

export default function ActivityCenter({ tasks, jobs, activeTask, workflow, onSelectTask, onRefresh }: Props) {
  const active = tasks.filter((task) => !["completed", "rejected", "cancelled", "expired"].includes(task.state));
  const reviewTasks = tasks.filter((task) => task.state === "awaiting_review" || task.state === "revision_requested");
  const runningJobs = jobs.filter((job) => ["queued", "running"].includes(job.status));
  const selectedStages = workflowStages(workflow, activeTask);
  const failedStage = selectedStages.find((stage) => stage.status === "failed");
  const attention = workflow?.status === "failed" || workflow?.status === "paused" || Boolean(workflow?.last_error) || Boolean(activeTask?.error_detail) || Boolean(failedStage);
  const currentStage = selectedStages.find((stage) => stage.status === "running");
  const selectedState = workflow?.status === "paused" ? "Paused · needs attention"
    : attention ? "Needs attention"
      : workflow?.status === "running" ? "Agent running"
        : workflow?.status ?? activeTask?.state ?? "No active run";

  return (
    <section className="activity-center neural-activity" aria-labelledby="activity-center-title">
      <div className="activity-center-head">
        <div>
          <p className="eyebrow">AGENT CONTROL ROOM</p>
          <h2 id="activity-center-title">Contribution pipeline</h2>
          <p>Follow each repository from discovery to pull-request review. Select a run to inspect its recorded stages.</p>
        </div>
        <button type="button" className="activity-refresh" onClick={onRefresh}>↻ Refresh</button>
      </div>

      <div className="activity-metrics">
        <div><strong>{active.length}</strong><span>Active pipelines</span></div>
        <div><strong>{reviewTasks.length}</strong><span>Needs review</span></div>
        <div><strong>{runningJobs.length}</strong><span>Background jobs</span></div>
        <div><strong>{tasks.filter((task) => task.state === "completed").length}</strong><span>Completed</span></div>
      </div>

      <div className="neural-layout">
        <aside className="neural-repo-rail">
          <div className="activity-column-title"><h3>Repository runs</h3><span>{tasks.length} total</span></div>
          {tasks.length === 0 ? <div className="activity-empty">No contribution pipeline has started yet. Start a task from a discovered issue to see its live execution graph.</div> :
            <ul className="activity-list">
              {tasks.map((task) => (
                <li key={task.id}>
                  <button type="button" className={`activity-task neural-repo-task ${activeTask?.id === task.id ? "selected" : ""}`} onClick={() => onSelectTask(task.id)}>
                    <span className={`activity-state-dot ${statusForTask(task.state)}`} />
                    <span className="activity-task-copy">
                      <strong>{task.repository_full_name}</strong>
                      <small>{task.title}</small>
                      <small className="neural-task-state">{task.state.replaceAll("_", " ")}</small>
                    </span>
                    <span className="activity-open">→</span>
                  </button>
                </li>
              ))}
            </ul>}
        </aside>

        <div className="neural-graph-panel">
          <div className="neural-graph-heading">
            <div>
              <p className="eyebrow">LIVE EXECUTION GRAPH</p>
              <h3>{activeTask?.repository_full_name ?? "Select a repository pipeline"}</h3>
              {activeTask ? <p>{activeTask.title}</p> : <p>Choose a repository run to inspect its agent journey.</p>}
            </div>
            <span className={`neural-run-state ${attention ? "attention" : workflow?.status ?? "idle"}`}><i />{selectedState}</span>
          </div>

          {activeTask ? <>
            <div className="neural-stage-canvas" role="list" aria-label="Repository contribution stages">
              {selectedStages.map((stage, index) => (
                <div className="neural-stage-wrap" key={stage.name}>
                  <div className={`neural-stage-node ${stage.status}`} role="listitem" aria-label={`${stage.name}: ${stage.status}`}>
                    <span className="neural-node-core">{stage.status === "succeeded" || stage.status === "skipped" ? "✓" : stage.status === "failed" ? "!" : index + 1}</span>
                    <strong>{stage.name}</strong>
                    <small>{stage.detail}</small>
                    <em>{stage.status.replaceAll("_", " ")}</em>
                    {stage.error ? <span className="neural-stage-error" title={stage.error}>Stage error</span> : null}
                  </div>
                  {index < selectedStages.length - 1 ? <div className={`neural-edge ${["succeeded", "skipped"].includes(stage.status) ? "complete" : ""}`}><i /></div> : null}
                </div>
              ))}
            </div>

            {attention ? <div className="neural-attention" role="alert">
              <strong>{workflow?.status === "paused" ? "Pipeline paused" : "Pipeline needs attention"}</strong>
              <p>{failedStage?.error ?? workflow?.last_error ?? activeTask.error_detail ?? "A workflow stage failed. Inspect the stage run and retry or resolve the issue from the task workspace."}</p>
            </div> : null}
            {!workflow ? <p className="neural-telemetry-note">No workflow stage records are available for this task yet. The highlighted phase is estimated from the task lifecycle state; it is not a live stage event.</p> : (
              <p className="neural-telemetry-note">Stage colors and errors come from recorded workflow runs. Current phase: {workflow.current_stage} · workflow {workflow.status} · retries {workflow.retry_count}/{workflow.max_retries}.</p>
            )}

            {activeTask.pull_request ? <div className="activity-pr-card neural-pr-card">
              <div><strong>Pull request #{activeTask.pull_request.pr_number}</strong><span className={`activity-pr-status ${activeTask.pull_request.ci_status}`}>{activeTask.pull_request.ci_status === "success" ? "Checks passed" : activeTask.pull_request.ci_status === "failure" ? "Checks failing" : "Checks pending"}</span></div>
              <p>{activeTask.pull_request.title}</p>
              <small>Review: {activeTask.pull_request.maintainer_outcome.replaceAll("_", " ")} · PR: {activeTask.pull_request.pr_state}</small>
              <a href={activeTask.pull_request.pr_url} target="_blank" rel="noreferrer">Open pull request ↗</a>
            </div> : null}
          </> : <div className="activity-empty">Select a repository run to view its eight-stage execution graph.</div>}
        </div>
      </div>

      {runningJobs.length > 0 ? <div className="activity-jobs">
        <strong>Background activity</strong>
        {runningJobs.slice(0, 4).map((job) => <span key={job.id}><i className={job.status} />{job.job_type.replaceAll("_", " ")} · {job.status} · attempt {job.attempts}/{job.max_attempts}</span>)}
      </div> : null}
    </section>
  );
}
