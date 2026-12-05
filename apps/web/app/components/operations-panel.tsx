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
}: OperationsPanelProps) {
  const [languagesInput, setLanguagesInput] = useState("");
  const [topicsInput, setTopicsInput] = useState("");
  const [excludedInput, setExcludedInput] = useState("");
  const [dailyLimit, setDailyLimit] = useState(5);
  const [defaultTokens, setDefaultTokens] = useState(40000);
  const [defaultSeconds, setDefaultSeconds] = useState(600);
  const [scheduleEnabled, setScheduleEnabled] = useState(true);
  const [autonomousWorkflowEnabled, setAutonomousWorkflowEnabled] = useState(true);
  const [scheduleCron, setScheduleCron] = useState("0 9 * * *");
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
      retention_days: retentionDays,
    });
  }

  return (
    <section id="operations" className="task-workspace" aria-labelledby="operations-heading">
      <div className="saved-header">
        <div>
          <p className="eyebrow">MANAGE · PREFERENCES, JOBS & METRICS</p>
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
            <strong>
              {sandboxQuota.used_cpu_ms.toLocaleString()} /{" "}
              {sandboxQuota.monthly_cpu_limit_ms.toLocaleString()} ms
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
          <p className="field-hint">{sandboxQuota.accounting_note}</p>
        </div>
      )}

      {readiness && (
        <div className="context-box" aria-label="Deployment readiness status">
          <div className="saved-header" style={{ marginBottom: "0.4rem" }}>
            <h4>
              Runtime readiness · <strong>{readiness.status}</strong>
            </h4>
            <span className="pill">
              {readiness.free_tier_mode ? "FREE_TIER_MODE active" : "Custom limits"}
            </span>
          </div>
          <p className="detail-meta">
            Database: <strong>{readiness.database.status}</strong> · Auth:{" "}
            <strong>{readiness.auth.status}</strong> · Sandbox ({readiness.sandbox_provider}):{" "}
            <strong>{readiness.sandbox.status}</strong>
            {readiness.redis && (
              <>
                {" "}
                · Rate limiting (Redis): <strong>{readiness.redis.status}</strong>
              </>
            )}
          </p>
          {readiness.redis?.status === "error" && readiness.redis.detail && (
            <p className="warning-text" role="status">
              {readiness.redis.detail}
            </p>
          )}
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
              Enable scheduled public discovery ({scheduleCron})
              <span className="field-hint">
                Search and save ranked public-repository opportunities on this UTC schedule.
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
          {jobs.length === 0 ? (
            <p className="empty-state">No background jobs queued yet.</p>
          ) : (
            <ul>
              {jobs.slice(0, 6).map((job) => (
                <li key={job.id} className="job-row">
                  <span>
                    <code>{job.job_type}</code> · <strong>{job.status}</strong> (attempts{" "}
                    {job.attempts}/{job.max_attempts})
                  </span>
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
              ))}
            </ul>
          )}
        </div>
      </div>
    </section>
  );
}
