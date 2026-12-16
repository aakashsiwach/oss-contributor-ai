"use client";

import { FormEvent, useEffect, useState } from "react";
import type {
  BackgroundJob,
  MetricsSummary,
  ReadinessSummary,
  SandboxQuotaSummary,
  UserPreferences,
  UserPreferenceUpdatePayload,
} from "../lib/tasks";
import { describeCron, formatCpuTime, jobStatusLabel } from "../lib/schedule";

const JOB_PAGE_SIZE = 10;

function formatJobTime(value: string | null | undefined): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date);
}

type RuntimeReadinessCheck = ReadinessSummary["database"];

function ReadinessDetailRow({
  label,
  check,
}: {
  label: string;
  check: RuntimeReadinessCheck | null | undefined;
}) {
  if (!check) return null;
  return (
    <div style={{ display: "grid", gridTemplateColumns: "minmax(9rem, 0.8fr) 1fr", gap: "0.7rem" }}>
      <strong>{label}</strong>
      <span>
        <strong>{check.status}</strong>
        {check.code ? <code style={{ marginLeft: "0.45rem" }}>{check.code}</code> : null}
        {check.detail ? <span className="field-hint" style={{ display: "block" }}>{check.detail}</span> : null}
      </span>
    </div>
  );
}

export type OperationsPanelProps = {
  metrics: MetricsSummary | null;
  sandboxQuota?: SandboxQuotaSummary | null;
  readiness?: ReadinessSummary | null;
  preferences: UserPreferences | null;
  jobs: BackgroundJob[];
  lastBackendSyncAt?: string | null;
  lastBackendSyncError?: string | null;
  loading: boolean;
  savingPrefs: boolean;
  runningJob: boolean;
  onRefresh: () => void;
  onSavePreferences: (payload: UserPreferenceUpdatePayload) => void;
  onEnqueueJob: (jobType: BackgroundJob["job_type"]) => void;
  onRunNextJob: () => void;
  onCancelJob: (jobId: string) => void;
  /** Open a contribution task (used to link workflow jobs to their task). */
  onOpenTask?: (taskId: string) => void;
};

export default function OperationsPanel({
  metrics,
  sandboxQuota,
  readiness,
  preferences,
  jobs,
  lastBackendSyncAt,
  lastBackendSyncError,
  loading,
  savingPrefs,
  runningJob,
  onRefresh,
  onSavePreferences,
  onEnqueueJob,
  onRunNextJob,
  onCancelJob,
  onOpenTask,
}: OperationsPanelProps) {
  const [visibleJobCount, setVisibleJobCount] = useState(JOB_PAGE_SIZE);
  const [languagesInput, setLanguagesInput] = useState("");
  const [topicsInput, setTopicsInput] = useState("");
  const [excludedInput, setExcludedInput] = useState("");
  const [dailyLimit, setDailyLimit] = useState(5);
  const [defaultTokens, setDefaultTokens] = useState(40000);
  const [defaultSeconds, setDefaultSeconds] = useState(600);
  const [scheduleEnabled, setScheduleEnabled] = useState(true);
  const [autonomousWorkflowEnabled, setAutonomousWorkflowEnabled] = useState(true);
  const [scheduleCron, setScheduleCron] = useState("0 9 * * *");
  const [ciMonitorEnabled, setCiMonitorEnabled] = useState(false);
  const [ciRepairEnabled, setCiRepairEnabled] = useState(false);
  const [ciMonitorCron, setCiMonitorCron] = useState("30 17 * * *");
  const [retentionDays, setRetentionDays] = useState(90);

  useEffect(() => {
    if (!preferences) {
      return;
    }
    setLanguagesInput(preferences.preferred_languages.join(", "));
    setTopicsInput(preferences.preferred_topics.join(", "));
    setExcludedInput(preferences.excluded_repositories.join(", "));
    setDailyLimit(preferences.daily_task_limit);
    setDefaultTokens(preferences.default_max_tokens);
    setDefaultSeconds(preferences.default_max_wall_seconds);
    setScheduleEnabled(preferences.schedule_enabled);
    setAutonomousWorkflowEnabled(preferences.autonomous_workflow_enabled);
    setScheduleCron(preferences.schedule_cron);
    setCiMonitorEnabled(preferences.ci_monitor_enabled);
    setCiRepairEnabled(preferences.ci_repair_enabled);
    setCiMonitorCron(preferences.ci_monitor_cron);
    setRetentionDays(preferences.retention_days);
  }, [preferences]);

  function handleSavePrefs(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const splitCsv = (raw: string) =>
      raw
        .split(",")
        .map((v) => v.trim())
        .filter(Boolean);
    onSavePreferences({
      preferred_languages: splitCsv(languagesInput),
      preferred_topics: splitCsv(topicsInput),
      excluded_repositories: splitCsv(excludedInput),
      daily_task_limit: dailyLimit,
      default_max_tokens: defaultTokens,
      default_max_wall_seconds: defaultSeconds,
      schedule_enabled: scheduleEnabled,
      autonomous_workflow_enabled: autonomousWorkflowEnabled,
      schedule_cron: scheduleCron.trim() || "0 9 * * *",
      ci_monitor_enabled: ciMonitorEnabled,
      ci_repair_enabled: ciRepairEnabled && ciMonitorEnabled,
      ci_monitor_cron: ciMonitorCron.trim() || "30 17 * * *",
      retention_days: retentionDays,
    });
  }

  return (
    <section id="operations" className="task-workspace" aria-labelledby="operations-heading">
      <div className="saved-header">
        <div>
          <p className="eyebrow">SETTINGS · PREFERENCES, JOBS & METRICS</p>
          <h3 id="operations-heading">Preferences, scheduled jobs & contribution metrics</h3>
        </div>
        <div className="backend-sync-indicator" role="status" aria-live="polite">
          <span className={lastBackendSyncError ? "backend-sync-dot is-warning" : "backend-sync-dot"} aria-hidden="true" />
          <span>
            {lastBackendSyncError
              ? lastBackendSyncAt
                ? `Partially synced ${new Date(lastBackendSyncAt).toLocaleTimeString()}`
                : "Backend sync unavailable"
              : lastBackendSyncAt
                ? `Backend synced ${new Date(lastBackendSyncAt).toLocaleTimeString()}`
                : "Connecting to backend…"}
          </span>
        </div>
        {lastBackendSyncError ? <p className="warning-text" role="status">{lastBackendSyncError}</p> : null}
        <button
          type="button"
          className="apply-filter-button"
          disabled={loading}
          onClick={onRefresh}
        >
          {loading ? "Refreshing…" : "Refresh metrics & jobs"}
        </button>
      </div>

      {metrics && (
        <div className="metrics-grid" role="region" aria-label="Usage and outcome metrics">
          <div className="metric-card">
            <span>Tasks</span>
            <strong>
              {metrics.completed_tasks}/{metrics.total_tasks} completed
            </strong>
          </div>
          <div className="metric-card">
            <span>Validation passed</span>
            <strong>{metrics.validation_passed_tasks}</strong>
          </div>
          <div className="metric-card">
            <span>Draft PRs / Merged</span>
            <strong>
              {metrics.total_pull_requests} / {metrics.merged_pull_requests}
            </strong>
          </div>
          <div className="metric-card">
            <span>Usage (Tokens / Cost)</span>
            <strong>
              {metrics.total_tokens_used.toLocaleString()} tok · ${metrics.total_cost_usd.toFixed(2)}
            </strong>
          </div>
        </div>
      )}

      {sandboxQuota && (
        <div className="context-box" aria-label="Sandbox provider and free-tier quota">
          <div className="saved-header" style={{ marginBottom: "0.4rem" }}>
            <h4>
              Isolated sandbox ({sandboxQuota.provider}) · {sandboxQuota.period_month}
            </h4>
            <span className="pill">
              {sandboxQuota.configured ? "Runner configured" : "Fail-closed (unconfigured)"}
            </span>
          </div>
          <p className="detail-meta">
            Active CPU used:{" "}
            <strong title={`${sandboxQuota.used_cpu_ms.toLocaleString()} / ${sandboxQuota.monthly_cpu_limit_ms.toLocaleString()} ms`}>
              {formatCpuTime(sandboxQuota.used_cpu_ms)} / {formatCpuTime(sandboxQuota.monthly_cpu_limit_ms)}
            </strong>{" "}
            · Runs: {sandboxQuota.total_runs_this_month}/{sandboxQuota.monthly_run_limit} · Active VMs:{" "}
            {sandboxQuota.active_sandboxes}/{sandboxQuota.max_concurrent_sandboxes}
          </p>
          {sandboxQuota.circuit_breaker_tripped && sandboxQuota.circuit_breaker_reason && (
            <p className="error-text" role="alert">
              Free-tier circuit breaker active: {sandboxQuota.circuit_breaker_reason}
            </p>
          )}
          {!sandboxQuota.circuit_breaker_tripped && sandboxQuota.soft_warning && (
            <p className="warning-text" role="status">
              Approaching monthly free-tier Sandbox CPU/run threshold.
            </p>
          )}
          <details className="advanced-details">
            <summary>Advanced</summary>
            <p className="field-hint">{sandboxQuota.accounting_note}</p>
          </details>
        </div>
      )}

      {readiness && (
        <div className="context-box" aria-label="Deployment readiness status">
          <div className="saved-header" style={{ marginBottom: "0.4rem" }}>
            <h4>
              Runtime readiness · <strong>{readiness.status}</strong>
            </h4>
            <span className="pill">
              {readiness.free_tier_mode ? "Free-tier limits apply" : "Custom limits"}
            </span>
          </div>
          <div className="detail-meta" style={{ display: "grid", gap: "0.5rem" }}>
            <ReadinessDetailRow label="Database" check={readiness.database} />
            <ReadinessDetailRow label="GitHub OAuth" check={readiness.auth} />
            <ReadinessDetailRow label={`Sandbox (${readiness.sandbox_provider})`} check={readiness.sandbox} />
            <ReadinessDetailRow label="Redis / rate limits" check={readiness.redis} />
            <ReadinessDetailRow label="AI provider capability" check={readiness.ai_provider} />
            <ReadinessDetailRow label="Worker hooks" check={readiness.webhooks} />
          </div>
          <details className="advanced-details">
            <summary>Diagnostic details</summary>
            <p className="field-hint">
              Stable issue codes identify the component and the next remediation step. Credentials,
              gateway URLs and provider response bodies are never shown here.
              Service {readiness.service} · {readiness.free_tier_mode ? "FREE_TIER_MODE active" : "FREE_TIER_MODE off"}
            </p>
          </details>
        </div>
      )}

      <div className="stack-grid">
        <form className="context-box" onSubmit={handleSavePrefs}>
          <h4>Contribution preferences, quotas & data retention</h4>
          <div className="task-form-grid">
            <div className="task-field">
              <label htmlFor="pref-languages">Preferred languages (CSV)</label>
              <input
                id="pref-languages"
                type="text"
                value={languagesInput}
                onChange={(e) => setLanguagesInput(e.target.value)}
                placeholder="Python, TypeScript"
              />
            </div>
            <div className="task-field">
              <label htmlFor="pref-topics">Preferred topics (CSV)</label>
              <input
                id="pref-topics"
                type="text"
                value={topicsInput}
                onChange={(e) => setTopicsInput(e.target.value)}
                placeholder="fastapi, cli"
              />
            </div>
          </div>
          <div className="task-field">
            <label htmlFor="pref-excluded">Excluded repositories (CSV owner/repo)</label>
            <input
              id="pref-excluded"
              type="text"
              value={excludedInput}
              onChange={(e) => setExcludedInput(e.target.value)}
              placeholder="org/noisy-repo"
            />
          </div>
          <div className="task-budget-row">
            <label>
              Daily limit
              <input
                type="number"
                min={1}
                max={100}
                value={dailyLimit}
                onChange={(e) => setDailyLimit(Number(e.target.value) || 5)}
              />
            </label>
            <label>
              Retention (days)
              <input
                type="number"
                min={7}
                max={365}
                value={retentionDays}
                onChange={(e) => setRetentionDays(Number(e.target.value) || 90)}
              />
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={scheduleEnabled}
                onChange={(e) => setScheduleEnabled(e.target.checked)}
              />{" "}
              Enable scheduled public discovery · {describeCron(scheduleCron)}
              <span className="field-hint">
                Search and save ranked public-repository opportunities on this schedule
                (cron <code>{scheduleCron}</code>, UTC).
              </span>
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={autonomousWorkflowEnabled}
                onChange={(e) => setAutonomousWorkflowEnabled(e.target.checked)}
              />{" "}
              Automatically start one workflow for the best qualified issue
              <span className="field-hint">
                Separate opt-in, disabled by default. PR submission still follows your Coding-agent policy.
              </span>
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={ciMonitorEnabled}
                onChange={(e) => setCiMonitorEnabled(e.target.checked)}
              />{" "}
              Enable scheduled CI monitoring for my owned repositories
              <span className="field-hint">
                Read-only scans of repositories owned by your connected GitHub account. Default schedule: 11:00 PM IST (cron is UTC).
              </span>
            </label>
            <label className="task-field">
              CI monitor schedule (five-field UTC cron)
              <input
                type="text"
                value={ciMonitorCron}
                onChange={(e) => setCiMonitorCron(e.target.value)}
                disabled={!ciMonitorEnabled}
                placeholder="30 17 * * *"
              />
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={ciRepairEnabled}
                onChange={(e) => setCiRepairEnabled(e.target.checked)}
                disabled={!ciMonitorEnabled}
              />{" "}
              Allow AI-assisted repair workflows for actionable CI failures
              <span className="field-hint">
                Requires AI_MODE and a configured sandbox. Repairs run through validation and remain in review-before-submit; no automatic merge.
              </span>
            </label>
            <button type="submit" className="save-button" disabled={savingPrefs}>
              {savingPrefs ? "Saving…" : "Save preferences"}
            </button>
          </div>
        </form>

        <div className="context-box">
          <h4>Background jobs</h4>
          <div className="card-actions" style={{ marginBottom: "0.65rem" }}>
            <button
              type="button"
              className="apply-filter-button"
              onClick={() => onEnqueueJob("scheduled_discovery")}
            >
              Queue discovery scan
            </button>
            <button
              type="button"
              className="apply-filter-button"
              onClick={() => onEnqueueJob("pr_status_sync")}
            >
              Queue PR status sync
            </button>
            <button
              type="button"
              className="apply-filter-button"
              onClick={() => onEnqueueJob("retention_cleanup")}
            >
              Queue retention cleanup
            </button>
            <button
              type="button"
              className="save-button"
              disabled={runningJob}
              onClick={onRunNextJob}
            >
              {runningJob ? "Running job…" : "Run next queued job"}
            </button>
          </div>
          <p className="field-hint">
            A job&apos;s status says whether the background job ran, not whether the contribution
            succeeded. Open the task to see the contribution&apos;s outcome.
          </p>
          {jobs.length === 0 ? (
            <p className="empty-state">No background jobs queued yet.</p>
          ) : (
            <>
            <ul>
              {jobs.slice(0, visibleJobCount).map((job) => {
                const taskId = typeof job.payload?.task_id === "string" ? job.payload.task_id : null;
                const stage = typeof job.payload?.stage === "string" ? job.payload.stage : null;
                const finishedAt = formatJobTime(job.completed_at);
                const createdAt = formatJobTime(job.created_at);
                return (
                <li key={job.id} className="job-row">
                  <span>
                    <code>{job.job_type.replaceAll("_", " ")}</code>
                    {stage ? <> · {stage}</> : null} · <strong>{jobStatusLabel(job.status)}</strong> (attempt{" "}
                    {job.attempts}/{job.max_attempts})
                  </span>
                  <span className="field-hint job-times">
                    {createdAt ? <>Queued {createdAt}</> : null}
                    {finishedAt ? <> · finished {finishedAt}</> : null}
                    {job.status === "queued" && formatJobTime(job.run_after) && new Date(job.run_after).getTime() > Date.now()
                      ? <> · runs after {formatJobTime(job.run_after)}</>
                      : null}
                  </span>
                  {taskId && onOpenTask ? (
                    <button type="button" className="link-button" onClick={() => onOpenTask(taskId)}>
                      Open task →
                    </button>
                  ) : null}
                  {job.job_type === "autonomous_discovery" && job.result && (
                    <>
                      <p className="field-hint">
                        Saved {String(job.result.saved_repository_count ?? 0)} repositories ·{" "}
                        {String(job.result.saved_issue_count ?? 0)} issues ·{" "}
                        {String(job.result.qualified_count ?? 0)} contribution-ready
                      </p>
                      {job.result.workflow_handoff_enabled === false ? (
                        <p className="field-hint">Automatic workflow handoff is disabled in Preferences.</p>
                      ) : null}
                      {job.result.workflow_handoff_enabled === true && job.result.handoff_queued === false ? (
                        <p className="field-hint">No candidate passed the automatic handoff qualification gate.</p>
                      ) : null}
                      {job.result.handoff_queued === true &&
                      typeof job.result.handoff_issue_url === "string" &&
                      /^https:\/\/github\.com\/[^/]+\/[^/]+\/issues\/\d+$/.test(job.result.handoff_issue_url) ? (
                        <p className="field-hint">
                          Workflow handoff {String(job.result.handoff_job_status ?? "queued")} for{" "}
                          <a href={job.result.handoff_issue_url} target="_blank" rel="noreferrer">
                            {job.result.handoff_issue_url}
                          </a>
                        </p>
                      ) : null}
                      {Array.isArray(job.result.candidate_results) &&
                        job.result.candidate_results.slice(0, 3).map((rawCandidate, index) => {
                          const candidate = rawCandidate as Record<string, unknown>;
                          const url =
                            typeof candidate.url === "string" &&
                            /^https:\/\/github\.com\/[^/]+\/[^/]+\/issues\/\d+$/.test(candidate.url)
                              ? candidate.url
                              : null;
                          return (
                            <p className="field-hint" key={String(candidate.github_id ?? index)}>
                              {url ? (
                                <a href={url} target="_blank" rel="noreferrer">
                                  {String(candidate.title ?? "Open issue")}
                                </a>
                              ) : (
                                String(candidate.title ?? "Open issue")
                              )}{" "}
                              · {String(candidate.repository ?? "Repository unavailable")} · score{" "}
                              {String(candidate.score ?? 0)} ·{" "}
                              {String(candidate.recommendation ?? "review")}
                            </p>
                          );
                        })}
                    </>
                  )}
                  {job.job_type === "ci_health_scan" && job.result ? (
                    <>
                      <p className="field-hint">
                        Scanned {String(job.result.repositories_scanned ?? 0)} repositories ·{" "}
                        {String(job.result.failing_repositories ?? 0)} failing ·{" "}
                        {String(job.result.failure_count ?? 0)} failed workflow runs · repair{" "}
                        {String(job.result.repair_status ?? "not requested")}
                      </p>
                      {job.result.repair_block_reason ? (
                        <p className="field-hint">
                          Repair not started: {String(job.result.repair_block_reason)}
                        </p>
                      ) : null}
                      {Array.isArray(job.result.repair_tasks) ? job.result.repair_tasks.slice(0, 5).map((rawRepair, index) => {
                        const repair = rawRepair as Record<string, unknown>;
                        const taskId = typeof repair.task_id === "string" ? repair.task_id : null;
                        return taskId && onOpenTask ? (
                          <button
                            type="button"
                            className="link-button"
                            key={taskId}
                            onClick={() => onOpenTask(taskId)}
                          >
                            Open CI repair task {index + 1} →
                          </button>
                        ) : null;
                      }) : null}
                    </>
                  ) : null}
                  {(job.status === "queued" || job.status === "running") && !job.cancel_requested && (
                    <button
                      type="button"
                      className="cancel-button"
                      onClick={() => onCancelJob(job.id)}
                    >
                      Cancel
                    </button>
                  )}
                </li>
                );
              })}
            </ul>
            {jobs.length > visibleJobCount ? (
              <button type="button" className="link-button" onClick={() => setVisibleJobCount((count) => count + JOB_PAGE_SIZE)}>
                Show {Math.min(JOB_PAGE_SIZE, jobs.length - visibleJobCount)} more of {jobs.length - visibleJobCount} older jobs
              </button>
            ) : null}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
