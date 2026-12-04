"use client";

import { useMemo, useState } from "react";
import type { ContributionTask, BackgroundJob, TaskDetail, WorkflowDetail } from "../lib/tasks";

type Props = {
  tasks: ContributionTask[];
  jobs: BackgroundJob[];
  syncError?: string | null;
  activeTask: TaskDetail | null;
  workflow: WorkflowDetail | null;
  onSelectTask: (id: string) => void;
  onRefresh: () => void;
  workflowBusy?: boolean;
  onPauseWorkflow?: (taskId: string) => void;
  onResumeWorkflow?: (taskId: string) => void;
  onRetryWorkflow?: (taskId: string) => void;
  onRetryFailedStage?: (taskId: string) => void;
  onRetryTask?: (taskId: string) => void;
  onCancelTask?: (taskId: string) => void;
  onApproveTask?: (taskId: string, input: { patchSha256: string; comment: string; waiveValidation: boolean; waiverReason: string }) => void;
  onRejectTask?: (taskId: string, comment: string) => void;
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
  if (["failed"].includes(state)) return "failed";
  if (["cancelled", "expired"].includes(state)) return "cancelled";
  if (["rejected"].includes(state)) return "blocked";
  if (["completed", "approved"].includes(state)) return "done";
  if (["awaiting_review", "revision_requested"].includes(state)) return "review";
  if (["created", "awaiting_execution"].includes(state)) return "queued";
  return "running";
}

type Incident = { id: string; source: string; category: string; title: string; detail: string; timestamp: string | null; severity: "critical" | "warning" };

function classifyFailure(message: string) {
  const value = message.toLowerCase();
  if (/rate.?limit|too many requests|429/.test(value)) return "GitHub/API rate limit";
  if (/permission|forbidden|unauthorized|401|403|access denied/.test(value)) return "Authentication / permissions";
  if (/timeout|timed out|deadline/.test(value)) return "Timeout";
  if (/provider|openai|anthropic|model|llm|token/.test(value)) return "AI provider";
  if (/sandbox|container|environment|dependency|install/.test(value)) return "Execution environment";
  if (/test|lint|type.?check|validation|assert/.test(value)) return "Validation";
  if (/pull.?request|branch|commit|git push/.test(value)) return "Git / pull request";
  if (/network|connection|dns|socket/.test(value)) return "Network";
  return "Unclassified failure";
}
function evidenceEntries(value: Record<string, unknown> | null | undefined) {
  return value ? Object.entries(value).filter(([, item]) => item !== null && item !== undefined && item !== "") : [];
}

function eventDescription(eventType: string, fromState: string | null, toState: string | null) {
  if (fromState && toState) return `Task moved from ${fromState.replaceAll("_", " ")} to ${toState.replaceAll("_", " ")}`;
  return eventType.replaceAll(/[._-]/g, " ").replace(/\\s+/g, " ").replace(/^\\w/, (letter) => letter.toUpperCase());
}

function formatTimestamp(value: string | null | undefined) {
  if (!value) return "Timestamp unavailable";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Timestamp unavailable";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

function formatDuration(seconds: number | null) {
  if (seconds === null || !Number.isFinite(seconds) || seconds < 0) return "—";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ${Math.round(seconds % 60)}s`;
  return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
}

function workflowStages(workflow: WorkflowDetail | null, task: ContributionTask | null) {
  const currentIndex = task ? taskStage[task.state] ?? 0 : 0;
  return stages.map((stage, index) => {
    const run = workflow?.stage_runs.slice().reverse().find((item) => stage.aliases.includes(item.stage_name as never));
    let status = run?.status ?? "queued";
    if (run?.status === "failed" && workflow?.status === "queued" && workflow.current_stage === stage.name) status = "queued";
    if (!run && workflow?.status === "running" && stage.aliases.includes(workflow.current_stage as never)) status = "running";
    if (!workflow && task) {
      if (index < currentIndex) status = "succeeded";
      else if (index === currentIndex && !["completed", "failed", "cancelled", "expired"].includes(task.state)) status = "running";
    }
    if (task?.state === "completed" && !run) status = "queued";
    const startedAt = run?.started_at ?? null;
    const endedAt = run?.ended_at ?? null;
    const elapsedSeconds = startedAt
      ? ((endedAt ? new Date(endedAt).getTime() : status === "running" ? Date.now() : NaN) - new Date(startedAt).getTime()) / 1000
      : null;
    return {
      ...stage,
      status,
      error: run?.error_detail ?? null,
      duration: elapsedSeconds !== null && Number.isFinite(elapsedSeconds) && elapsedSeconds >= 0
        ? formatDuration(elapsedSeconds)
        : "Duration unavailable",
    };
  });
}

export default function ActivityCenter({ tasks, jobs, activeTask, workflow, syncError, onSelectTask, onRefresh, workflowBusy = false, onPauseWorkflow, onResumeWorkflow, onRetryWorkflow, onRetryFailedStage, onRetryTask, onCancelTask, onApproveTask, onRejectTask }: Props) {
  const active = tasks.filter((task) => !["completed", "rejected", "cancelled", "expired"].includes(task.state));
  const reviewTasks = tasks.filter((task) => task.state === "awaiting_review" || task.state === "revision_requested");
  const runningTasks = tasks.filter((task) => ["qualifying", "context_building", "analyzing", "planning", "executing", "validating"].includes(task.state));
  const failedTasks = tasks.filter((task) => task.state === "failed");
  const completedTasks = tasks.filter((task) => task.state === "completed");
  const measuredDurations = tasks
    .filter((task) => task.started_at && task.ended_at)
    .map((task) => (new Date(task.ended_at!).getTime() - new Date(task.started_at!).getTime()) / 1000)
    .filter((duration) => Number.isFinite(duration) && duration >= 0);
  const averageDuration = measuredDurations.length
    ? measuredDurations.reduce((total, duration) => total + duration, 0) / measuredDurations.length
    : null;
  const runningJobs = jobs.filter((job) => ["queued", "running"].includes(job.status));
  const latestDiscoveryJob = jobs.find((job) => job.job_type === "autonomous_discovery");
  const deferredDiscoveryJob = jobs.find((job) =>
    ["autonomous_discovery", "scheduled_discovery"].includes(job.job_type) &&
    job.status === "queued" &&
    Boolean(job.error_detail?.toLowerCase().includes("rate limit")) &&
    new Date(job.run_after).getTime() > Date.now(),
  );
  const [statusFilter, setStatusFilter] = useState("all");
  const [repositoryFilter, setRepositoryFilter] = useState("all");
  const [searchQuery, setSearchQuery] = useState("");
  const [reviewComment, setReviewComment] = useState("");
  const repositories = useMemo(
    () => Array.from(new Set(tasks.map((task) => task.repository_full_name))).sort(),
    [tasks],
  );
  const visibleTasks = useMemo(() => tasks.filter((task) => {
    const status = statusForTask(task.state);
    const matchesStatus = statusFilter === "all" || status === statusFilter;
    const matchesRepository = repositoryFilter === "all" || task.repository_full_name === repositoryFilter;
    const query = searchQuery.trim().toLowerCase();
    const matchesSearch = !query || task.repository_full_name.toLowerCase().includes(query) ||
      task.title.toLowerCase().includes(query) || String(task.issue_number ?? "").includes(query);
    return matchesStatus && matchesRepository && matchesSearch;
  }), [tasks, statusFilter, repositoryFilter, searchQuery]);
  const repoSummaries = useMemo(() => repositories.map((repository) => {
    const repoTasks = tasks.filter((task) => task.repository_full_name === repository);
    return {
      name: repository,
      total: repoTasks.length,
      active: repoTasks.filter((task) => ["running", "queued"].includes(statusForTask(task.state))).length,
      failed: repoTasks.filter((task) => statusForTask(task.state) === "failed").length,
      review: repoTasks.filter((task) => statusForTask(task.state) === "review").length,
    };
  }), [repositories, tasks]);
  const selectedStages = workflowStages(workflow, activeTask);
  const executionEvents = useMemo(() => {
    if (!activeTask) return [];
    const audit = activeTask.audit_events.map((event) => ({
      id: `audit-${event.id}`,
      kind: "Task event",
      title: eventDescription(event.event_type, event.from_state, event.to_state),
      detail: event.actor ? `Actor: ${event.actor}` : "",
      timestamp: event.created_at,
    }));
    const stageEvents = (workflow?.stage_runs ?? []).flatMap((run) => {
      const events = [];
      if (run.started_at) {
        events.push({
          id: `stage-${run.id}-started`,
          kind: run.attempt > 1 ? "Workflow retry" : "Stage started",
          title: `${run.stage_name} · started`,
          detail: run.attempt > 1 ? `Retry attempt ${run.attempt}` : "Stage execution started",
          timestamp: run.started_at,
        });
      }
      if (run.ended_at) {
        const elapsed = run.started_at
          ? (new Date(run.ended_at).getTime() - new Date(run.started_at).getTime()) / 1000
          : null;
        events.push({
          id: `stage-${run.id}-ended`,
          kind: run.status === "failed" ? "Stage failure" : "Stage completed",
          title: `${run.stage_name} · ${run.status.replaceAll("_", " ")}`,
          detail: run.error_detail ?? (elapsed !== null && Number.isFinite(elapsed)
            ? `Duration ${formatDuration(elapsed)} · attempt ${run.attempt}`
            : `Attempt ${run.attempt}`),
          timestamp: run.ended_at,
        });
      }
      return events;
    });
    return [...audit, ...stageEvents]
      .filter((event) => Boolean(event.timestamp))
      .sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime());
  }, [activeTask, workflow]);
  const completedStageCount = workflow ? selectedStages.filter((stage) => stage.status === "succeeded" || stage.status === "skipped").length : 0;
  const incidents = useMemo(() => {
    const items: Incident[] = [];
    if (activeTask?.error_detail) items.push({ id: "task-" + activeTask.id, source: "Task", category: classifyFailure(activeTask.error_detail), title: "Task reported an error", detail: activeTask.error_detail, timestamp: activeTask.updated_at, severity: "critical" });
    for (const run of workflow?.stage_runs ?? []) {
      if (run.status === "failed" || run.error_detail) {
        const detail = run.error_detail ?? ("Stage " + run.stage_name + " reported status " + run.status);
        const rateLimited = /rate.?limit|too many requests|429/i.test(detail);
        items.push({ id: "stage-" + run.id, source: "Stage · " + run.stage_name, category: classifyFailure(detail), title: rateLimited ? run.stage_name + " deferred by GitHub rate limit" : run.stage_name + " failed", detail, timestamp: run.ended_at ?? run.updated_at, severity: rateLimited ? "warning" : "critical" });
      }
    }
    for (const job of jobs) {
      if (job.status === "failed" || job.status === "dead_letter" || job.error_detail) {
        const detail = job.error_detail ?? ("Background job status: " + job.status);
        items.push({ id: "job-" + job.id, source: "Background job · " + job.job_type.replaceAll("_", " "), category: classifyFailure(detail), title: "Background job " + job.status.replaceAll("_", " "), detail, timestamp: job.completed_at ?? job.updated_at, severity: "critical" });
      }
    }
    const lastSignal = [workflow?.updated_at, ...(workflow?.stage_runs ?? []).map((run) => run.updated_at)].filter((value): value is string => Boolean(value)).sort((a, b) => new Date(b).getTime() - new Date(a).getTime())[0];
    if (workflow?.status === "running" && lastSignal) {
      const ageMs = Date.now() - new Date(lastSignal).getTime();
      if (Number.isFinite(ageMs) && ageMs > 10 * 60 * 1000) items.push({ id: "stalled-" + workflow.id, source: "Workflow monitor", category: "No recent recorded updates", title: "Possibly stalled run", detail: "No workflow update has been recorded for " + Math.floor(ageMs / 60000) + " minutes. This is a stale-update heuristic, not a worker-heartbeat signal.", timestamp: lastSignal, severity: "warning" });
    }
    return items.sort((a, b) => new Date(b.timestamp ?? 0).getTime() - new Date(a.timestamp ?? 0).getTime());
  }, [activeTask, workflow, jobs]);
  const progressPercent = Math.round((completedStageCount / stages.length) * 100);
  const lastRecordedSignal = [activeTask?.updated_at, workflow?.updated_at, ...(workflow?.stage_runs ?? []).map((run) => run.updated_at)]
    .filter((value): value is string => Boolean(value))
    .sort((a, b) => new Date(b).getTime() - new Date(a).getTime())[0] ?? null;
  const failedStage = selectedStages.find((stage) => stage.status === "failed");
  const attention = workflow?.status === "failed" || workflow?.status === "paused" || Boolean(workflow?.last_error) || Boolean(activeTask?.error_detail) || Boolean(failedStage);
  const currentStage = selectedStages.find((stage) => stage.status === "running");
  const selectedState = workflow?.status === "paused" ? "Paused · needs attention"
    : attention ? "Needs attention"
      : workflow?.status === "running" ? "Agent running"
        : workflow?.status ?? activeTask?.state ?? "No active run";

  return (
    <section className="activity-center neural-activity" aria-labelledby="activity-center-title">
      {syncError ? <p className="warning-text" role="status">Live contribution sync issue: {syncError}. Showing the last known task and workflow data.</p> : null}
      <div className="activity-center-head">
        <div>
          <p className="eyebrow">AGENT CONTROL ROOM</p>
          <h2 id="activity-center-title">Contribution pipeline</h2>
          <p>Follow each repository from discovery to pull-request review. Select a run to inspect its recorded stages.</p>
        </div>
        <button type="button" className="activity-refresh" onClick={onRefresh}>↻ Refresh</button>
      </div>

      <div className="activity-metrics" aria-label="Pipeline overview">
        <div className="metric-active"><strong>{active.length}</strong><span>Active pipelines</span></div>
        <div className="metric-complete"><strong>{completedTasks.length}</strong><span>Completed</span></div>
        <div className="metric-running"><strong>{runningTasks.length}</strong><span>In progress</span></div>
        <div className="metric-failed"><strong>{failedTasks.length}</strong><span>Failed</span></div>
        <div className="metric-duration"><strong>{formatDuration(averageDuration)}</strong><span>Average duration · {measuredDurations.length} measured</span></div>
      </div>

      {latestDiscoveryJob ? (
        <div className="autonomous-queue-status" role="status" aria-live="polite">
          <strong>
            {latestDiscoveryJob.status === "queued" && deferredDiscoveryJob?.id === latestDiscoveryJob.id
              ? "GitHub rate limit · retry scheduled"
              : latestDiscoveryJob.status === "queued"
              ? "Autonomous discovery queued"
              : latestDiscoveryJob.status === "running"
                ? "Autonomous discovery running"
                : latestDiscoveryJob.status === "succeeded"
                  ? "Latest autonomous discovery completed"
                  : `Autonomous discovery ${latestDiscoveryJob.status}`}
          </strong>
          {deferredDiscoveryJob?.id === latestDiscoveryJob.id ? (
            <span>
              {latestDiscoveryJob.error_detail} Retry scheduled for {formatTimestamp(latestDiscoveryJob.run_after)}. The worker will resume automatically.
            </span>
          ) : latestDiscoveryJob.status === "succeeded" && latestDiscoveryJob.result ? (
            <span>
              {String(latestDiscoveryJob.result.qualified_count ?? 0)} qualified issues ·{" "}
              {String(latestDiscoveryJob.result.saved_repository_count ?? 0)} repositories saved ·{" "}
              {latestDiscoveryJob.result.handoff_queued === true ? "workflow handoff queued" : "no workflow handoff"}
            </span>
          ) : latestDiscoveryJob.status === "failed" ? (
            <span>{latestDiscoveryJob.error_detail ?? "The discovery job failed. Check Operations for details."}</span>
          ) : (
            <span>{runningJobs.length} background job(s) currently queued or running.</span>
          )}
        </div>
      ) : null}

      <div className="neural-fleet-summary" aria-label="Repository fleet summary">
        {repoSummaries.length ? repoSummaries.map((repo) => (
          <button type="button" key={repo.name} className={repositoryFilter === repo.name ? "neural-fleet-chip selected" : "neural-fleet-chip"} onClick={() => setRepositoryFilter(repositoryFilter === repo.name ? "all" : repo.name)}>
            <strong>{repo.name}</strong><span>{repo.total} runs</span>
            {repo.active > 0 ? <em>{repo.active} active</em> : null}
            {repo.failed > 0 ? <em className="failed">{repo.failed} failed</em> : null}
            {repo.review > 0 ? <em className="review">{repo.review} review</em> : null}
          </button>
        )) : <p className="neural-fleet-empty">Repository activity will appear here when tasks are created.</p>}
      </div>

      <div className="neural-layout">
        <aside className="neural-repo-rail">
          <div className="activity-column-title"><h3>Recent runs</h3><span>{visibleTasks.length} of {tasks.length} runs</span></div>
          <div className="neural-board-filters">
            <input aria-label="Search repository runs" type="search" placeholder="Search repo, issue or task…" value={searchQuery} onChange={(event) => setSearchQuery(event.target.value)} />
            <select aria-label="Filter by repository" value={repositoryFilter} onChange={(event) => setRepositoryFilter(event.target.value)}>
              <option value="all">All repositories</option>
              {repositories.map((repository) => <option key={repository} value={repository}>{repository}</option>)}
            </select>
            <select aria-label="Filter by pipeline status" value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="all">All statuses</option>
              <option value="running">Running</option>
              <option value="queued">Queued</option>
              <option value="failed">Failed</option>
              <option value="review">Needs review</option>
              <option value="done">Completed</option>
              <option value="blocked">Rejected</option>
              <option value="cancelled">Cancelled / expired</option>
            </select>
          </div>
          {tasks.length === 0 ? <div className="activity-empty">No contribution pipeline has started yet. Start a task from a discovered issue to see its live execution graph.</div> : visibleTasks.length === 0 ? <div className="activity-empty">No runs match these filters. Clear the search or choose a different status or repository.</div> :
            <ul className="activity-list">
              {visibleTasks.map((task) => (
                <li key={task.id}>
                  <button type="button" className={`activity-task neural-repo-task ${activeTask?.id === task.id ? "selected" : ""}`} onClick={() => onSelectTask(task.id)}>
                    <span className={`activity-state-dot ${statusForTask(task.state)}`} />
                    <span className="activity-task-copy">
                      <strong>{task.repository_full_name}</strong>
                      <small>{task.title}</small>
                      <small className="neural-task-state">{task.state.replaceAll("_", " ")}</small>
                      {task.issue_number ? <small className="neural-issue-number">Issue #{task.issue_number}</small> : null}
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
              <p className="eyebrow">LINEAR EXECUTION PIPELINE</p>
              <h3>{activeTask?.repository_full_name ?? "Select a repository pipeline"}</h3>
              {activeTask ? <p>{activeTask.title}</p> : <p>Choose a repository run to inspect its agent journey.</p>}
            </div>
            <span className={`neural-run-state ${attention ? "attention" : workflow?.status ?? "idle"}`}><i />{selectedState}</span>
          </div>
          {activeTask ? <div className="neural-run-meta" aria-label="Selected run details">
            <span><small>Issue</small><strong>{activeTask.issue_number ? `#${activeTask.issue_number}` : "Not linked"}</strong></span>
            <span><small>Agent</small><strong>{activeTask.agent_provider ?? "Not assigned"}{activeTask.agent_model ? ` · ${activeTask.agent_model}` : ""}</strong></span>
            <span><small>Duration</small><strong>{formatDuration(activeTask.started_at ? ((activeTask.ended_at ? new Date(activeTask.ended_at).getTime() : Date.now()) - new Date(activeTask.started_at).getTime()) / 1000 : null)}</strong></span>
            <span><small>Retries</small><strong>{activeTask.retry_count} / {activeTask.budget.max_retries}</strong></span>
            <a href={activeTask.github_url} target="_blank" rel="noreferrer">Open issue ↗</a>
          </div> : null}

          {activeTask ? <>
            <div className="neural-recovery-panel">
              <div className="neural-event-heading"><div><p className="eyebrow">RECOVERY & HUMAN CONTROL</p><h4>Run controls</h4></div><span>{workflow?.status ?? activeTask.state.replaceAll("_", " ")}</span></div>
              <div className="neural-recovery-actions">
                {workflow?.status === "running" || workflow?.status === "queued" ? <button type="button" disabled={workflowBusy} onClick={() => onPauseWorkflow?.(activeTask.id)}>Pause workflow</button> : null}
                {workflow?.status === "paused" ? <button type="button" disabled={workflowBusy} onClick={() => onResumeWorkflow?.(activeTask.id)}>Resume workflow</button> : null}
                {workflow?.status === "failed" ? <button type="button" disabled={workflowBusy || !onRetryFailedStage} onClick={() => onRetryFailedStage?.(activeTask.id)}>Retry failed stage</button> : null}
                {!workflow && (activeTask.state === "failed" || activeTask.state === "revision_requested") && activeTask.retry_count < activeTask.budget.max_retries ? <button type="button" disabled={workflowBusy} onClick={() => onRetryTask?.(activeTask.id)}>Retry task</button> : null}
                {!["completed", "rejected", "cancelled", "expired"].includes(activeTask.state) ? <button type="button" className="danger" disabled={workflowBusy} onClick={() => onCancelTask?.(activeTask.id)}>Cancel run</button> : null}
              </div>
              {activeTask.state === "awaiting_review" && activeTask.patch_metadata && onApproveTask ? <div className="neural-human-approval">
                <strong>Human approval required</strong>
                <p>Approval applies to patch <code>{activeTask.patch_metadata.patch_sha256.slice(0, 16)}…</code>. Review the patch and validation evidence in the task workspace before deciding.</p>
                <textarea aria-label="Review comment" value={reviewComment} onChange={(event) => setReviewComment(event.target.value)} placeholder="Add an approval or rejection note…" rows={2} />
                <div className="neural-recovery-actions">
                  <button type="button" disabled={workflowBusy || activeTask.validation_results?.overall_status !== "passed"} onClick={() => onApproveTask(activeTask.id, { patchSha256: activeTask.patch_metadata!.patch_sha256, comment: reviewComment.trim(), waiveValidation: false, waiverReason: "" })}>Approve validated patch</button>
                  <button type="button" className="danger" disabled={workflowBusy || !reviewComment.trim()} onClick={() => onRejectTask?.(activeTask.id, reviewComment.trim())}>Reject patch</button>
                </div>
                {activeTask.validation_results?.overall_status !== "passed" ? <small>Approval is disabled until validation passes. Use the task workspace for any permitted validation waiver workflow.</small> : null}
              </div> : null}
            </div>
            <div className="linear-pipeline-legend" aria-label="Pipeline status legend">
              <span><i className="succeeded" />Completed</span>
              <span><i className="running" />Running</span>
              <span><i className="failed" />Failed / blocked</span>
              <span><i className="queued" />Queued / not started</span>
            </div>
            <p className="linear-pipeline-caption">Stages run in sequence from discovery through contribution tracking. Each node reflects recorded stage data; colors are never inferred from layout alone.</p>
            <div className="neural-stage-canvas" role="list" aria-label="Repository contribution stages">
              {selectedStages.map((stage, index) => (
                <div className="neural-stage-wrap" key={stage.name}>
                  <div className={`neural-stage-node ${stage.status}`} role="listitem" aria-label={`${stage.name}: ${stage.status}`}>
                    <span className="neural-node-core">{stage.status === "succeeded" || stage.status === "skipped" ? "✓" : stage.status === "failed" ? "!" : index + 1}</span>
                    <strong>{stage.name}</strong>
                    <small>{stage.detail}</small>
                    <em>{stage.status.replaceAll("_", " ")}</em>
                    <span className="neural-stage-duration">{stage.duration}</span>
                    {stage.error ? <span className="neural-stage-error" title={stage.error}>Stage error</span> : null}
                    {(() => {
                      const run = workflow?.stage_runs.slice().reverse().find((item) => stage.aliases.includes(item.stage_name as never));
                      const evidence = evidenceEntries(run?.evidence);
                      const outputs = evidenceEntries(run?.output_data);
                      return run && (evidence.length || outputs.length) ? <details className="neural-stage-evidence">
                        <summary>Evidence · {evidence.length + outputs.length}</summary>
                        {[...evidence.map(([key, value]) => ["Evidence · " + key, value] as const), ...outputs.map(([key, value]) => ["Output · " + key, value] as const)].map(([key, value]) => <p key={key}><b>{key}:</b> {typeof value === "string" ? value : JSON.stringify(value)}</p>)}
                      </details> : null;
                    })()}
                  </div>
                  {index < selectedStages.length - 1 ? <div className={`neural-edge ${["succeeded", "skipped"].includes(stage.status) ? "complete" : ""}`}><i /></div> : null}
                </div>
              ))}
            </div>

            {workflow ? <div className="neural-progress-panel">
              <div className="neural-progress-copy"><strong>Recorded workflow progress</strong><span>{completedStageCount} / {stages.length} stages completed · {progressPercent}%</span></div>
              <div className="neural-progress-track" role="progressbar" aria-label="Recorded workflow stage completion" aria-valuemin={0} aria-valuemax={stages.length} aria-valuenow={completedStageCount}>
                <span style={{ width: `${progressPercent}%` }} />
              </div>
              <p>Last recorded activity: {formatTimestamp(lastRecordedSignal)}. This is derived from task/workflow update timestamps, not a dedicated worker heartbeat.</p>
            </div> : <p className="neural-telemetry-note">Workflow progress is unavailable until stage records are created.</p>}

            {attention ? <div className="neural-attention" role="alert">
              <strong>{workflow?.status === "paused" ? "Pipeline paused" : "Pipeline needs attention"}</strong>
              <p>{failedStage?.error ?? workflow?.last_error ?? activeTask.error_detail ?? "A workflow stage failed. Inspect the stage run and retry or resolve the issue from the task workspace."}</p>
            </div> : null}
            {!workflow ? <p className="neural-telemetry-note">No workflow stage records are available for this task yet. The highlighted phase is estimated from the task lifecycle state; it is not a live stage event.</p> : (
              <p className="neural-telemetry-note">Stage colors and errors come from recorded workflow runs. Current phase: {workflow.current_stage} · workflow {workflow.status} · retries {workflow.retry_count}/{workflow.max_retries}.</p>
            )}

            <div className="neural-incident-panel">
              <div className="neural-event-heading"><div><p className="eyebrow">FAILURE INTELLIGENCE</p><h4>Incident queue</h4></div><span>{incidents.length} open signals</span></div>
              {incidents.length ? <ol className="neural-incident-list">
                {incidents.map((incident) => <li key={incident.id} className={incident.severity}>
                  <div className="neural-incident-top"><span>{incident.category}</span><small>{incident.source}</small></div>
                  <strong>{incident.title}</strong><p>{incident.detail}</p><time>{formatTimestamp(incident.timestamp)}</time>
                </li>)}
              </ol> : <div className="activity-empty">No recorded failures or stale-update warnings for this selected run.</div>}
            </div>

            <div className="neural-event-panel">
              <div className="neural-event-heading"><div><p className="eyebrow">EXECUTION TRACE</p><h4>Recent activity</h4></div><span>{executionEvents.length} recorded events</span></div>
              {executionEvents.length ? <ol className="neural-event-list">
                {executionEvents.slice(-12).map((event) => (
                  <li key={event.id}>
                    <span className={event.kind === "Stage failure" ? "neural-event-marker failure" : event.kind === "Workflow retry" ? "neural-event-marker retry" : event.kind.includes("Stage") ? "neural-event-marker stage" : "neural-event-marker"} />
                    <div className="neural-event-copy"><small>{event.kind}</small><strong>{event.title}</strong>{event.detail ? <p>{event.detail}</p> : null}</div>
                    <time dateTime={event.timestamp}>{formatTimestamp(event.timestamp)}</time>
                  </li>
                ))}
              </ol> : <div className="activity-empty">No task audit events or workflow stage timestamps have been recorded for this run yet.</div>}
            </div>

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
