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

const taskLabels: Record<string, string> = {
  created: "Queued for planning", qualifying: "Checking eligibility",
  context_building: "Building repository context", analyzing: "Analyzing issue",
  planning: "Creating implementation plan", awaiting_execution: "Ready to build",
  executing: "Agent is implementing", validating: "Running validation",
  awaiting_review: "Waiting for your review", approved: "Approved",
  rejected: "Rejected", revision_requested: "Changes requested",
  completed: "Completed", failed: "Failed", cancelled: "Cancelled", expired: "Expired",
};

const stageLabels: Record<string, string> = {
  discovery: "Discovery", qualification: "Qualification", context: "Repository context",
  analysis: "Issue analysis", planning: "Planning", execution: "Implementation",
  validation: "Validation", review: "Review", pull_request: "Pull request",
  pr_submission: "Submitting PR", pr_status_sync: "PR status sync",
};

function taskTone(state: string) {
  if (["failed", "rejected", "cancelled", "expired"].includes(state)) return "failed";
  if (["completed", "approved"].includes(state)) return "done";
  if (["awaiting_review", "revision_requested"].includes(state)) return "review";
  if (["created", "awaiting_execution"].includes(state)) return "queued";
  return "running";
}

export default function ActivityCenter({ tasks, jobs, activeTask, workflow, onSelectTask, onRefresh }: Props) {
  const active = tasks.filter(t => !["completed", "rejected", "cancelled", "expired"].includes(t.state));
  const runningJobs = jobs.filter(j => ["queued", "running"].includes(j.status));
  const reviewTasks = tasks.filter(t => t.state === "awaiting_review" || t.state === "revision_requested");
  const pullRequest = activeTask?.pull_request;
  const activeStage = workflow?.stage_runs.find(s => s.status === "running") ??
    workflow?.stage_runs.find(s => s.status === "queued");
  const activity = tasks.slice(0, 5);

  return (
    <section className="activity-center" aria-labelledby="activity-center-title">
      <div className="activity-center-head">
        <div>
          <p className="eyebrow">LIVE WORKSPACE</p>
          <h2 id="activity-center-title">Work in progress</h2>
          <p>Track agent runs, approvals, pull requests, and background jobs without switching tabs.</p>
        </div>
        <button type="button" className="activity-refresh" onClick={onRefresh}>↻ Refresh</button>
      </div>
      <div className="activity-metrics">
        <div><strong>{active.length}</strong><span>Active tasks</span></div>
        <div><strong>{reviewTasks.length}</strong><span>Needs review</span></div>
        <div><strong>{runningJobs.length}</strong><span>Background jobs</span></div>
        <div><strong>{tasks.filter(t => t.state === "completed").length}</strong><span>Completed</span></div>
      </div>
      <div className="activity-grid">
        <div className="activity-column">
          <div className="activity-column-title"><h3>Contribution pipeline</h3><span>{tasks.length} tasks</span></div>
          {activity.length === 0 ? <div className="activity-empty">No contribution tasks yet. Discover an issue and start a task to see its progress here.</div> :
            <ul className="activity-list">
              {activity.map(task => (
                <li key={task.id}>
                  <button type="button" className="activity-task" onClick={() => onSelectTask(task.id)}>
                    <span className={`activity-state-dot ${taskTone(task.state)}`} />
                    <span className="activity-task-copy">
                      <strong>{task.title}</strong>
                      <small>{task.repository_full_name} · {taskLabels[task.state] ?? task.state}</small>
                    </span>
                    <span className="activity-open">View →</span>
                  </button>
                </li>
              ))}
            </ul>}
        </div>
        <div className="activity-column activity-focus">
          <div className="activity-column-title"><h3>Current run</h3><span>{workflow?.status ?? activeTask?.state ?? "Idle"}</span></div>
          {activeTask ? <>
            <strong className="activity-focus-title">{activeTask.title}</strong>
            <p className="activity-muted">{activeTask.repository_full_name}</p>
            <div className="activity-current-stage">
              <span className={`activity-state-dot ${taskTone(activeTask.state)}`} />
              <div><strong>{taskLabels[activeTask.state] ?? activeTask.state}</strong>
                <small>{activeStage ? (stageLabels[activeStage.stage_name] ?? activeStage.stage_name) : workflow?.current_stage ? (stageLabels[workflow.current_stage] ?? workflow.current_stage) : "No workflow stage currently running"}</small>
              </div>
            </div>
            {workflow?.stage_runs?.length ? <div className="activity-stage-track">
              {workflow.stage_runs.map(stage => <span key={stage.id} title={`${stage.stage_name}: ${stage.status}`} className={`activity-stage ${stage.status}`} />)}
            </div> : null}
            {pullRequest ? <div className="activity-pr-card">
              <div><strong>PR #{pullRequest.pr_number}</strong><span className={`activity-pr-status ${pullRequest.ci_status}`}>{pullRequest.ci_status === "success" ? "Checks passed" : pullRequest.ci_status === "failure" ? "Checks failing" : "Checks pending"}</span></div>
              <p>{pullRequest.title}</p>
              <small>Review: {pullRequest.maintainer_outcome.replaceAll("_", " ")} · PR: {pullRequest.pr_state}</small>
              <a href={pullRequest.pr_url} target="_blank" rel="noreferrer">Open pull request ↗</a>
            </div> : <p className="activity-muted">Pull request status will appear here once a PR is created for this task.</p>}
          </> : <div className="activity-empty">Select a task to see its live run, stage progress, and pull-request status.</div>}
        </div>
      </div>
      {runningJobs.length > 0 ? <div className="activity-jobs">
        <strong>Background activity</strong>
        {runningJobs.slice(0, 3).map(job => <span key={job.id}><i className={job.status} />{job.job_type.replaceAll("_", " ")} · {job.status} · attempt {job.attempts}/{job.max_attempts}</span>)}
      </div> : null}
    </section>
  );
}
