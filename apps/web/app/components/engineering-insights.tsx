"use client";

import { useCallback, useEffect, useState } from "react";

type Build = {
  id: number;
  name: string;
  branch?: string;
  status?: string;
  conclusion?: string;
  event?: string;
  html_url?: string;
  created_at?: string;
  updated_at?: string;
  run_number?: number;
  run_attempt?: number;
};
type OwnedCIRepository = {
  repository: string;
  default_branch?: string | null;
  state: "healthy" | "failing" | "in_progress" | "no_workflows" | "unavailable";
  reason?: string | null;
  latest_run?: {
    id: number;
    name?: string;
    status?: string;
    conclusion?: string | null;
    html_url?: string;
    created_at?: string;
    updated_at?: string;
  } | null;
};
type OwnedCIScan = {
  account: string;
  repositories_scanned: number;
  repository_limit: number;
  truncated: boolean;
  counts: Record<OwnedCIRepository["state"], number>;
  items: OwnedCIRepository[];
};
type Job = {
  id: number;
  name: string;
  status?: string;
  conclusion?: string;
  steps?: Array<{ name: string; status?: string; conclusion?: string }>;
};
type PR = {
  number: number;
  title: string;
  state: string;
  html_url: string;
  updated_at?: string;
  created_at?: string;
  closed_at?: string;
  comments?: number;
  labels?: string[];
  repository_url?: string;
};
type PRUser = { login?: string };
type PRReview = {
  id?: number;
  state?: string;
  body?: string | null;
  submitted_at?: string | null;
  user?: PRUser | null;
  html_url?: string;
};
type PRComment = {
  id?: number;
  body?: string | null;
  created_at?: string;
  updated_at?: string;
  user?: PRUser | null;
  html_url?: string;
};
type PRInlineComment = {
  id?: number;
  body?: string | null;
  path?: string;
  line?: number | null;
  original_line?: number | null;
  created_at?: string;
  user?: PRUser | null;
  html_url?: string;
  diff_hunk?: string;
};
type PRCommit = { sha?: string; message?: string; html_url?: string };
type PRCheck = {
  id?: number;
  name?: string;
  status?: string;
  conclusion?: string | null;
  html_url?: string;
  started_at?: string;
  completed_at?: string;
};
type PRDetail = {
  pull_request: {
    number?: number;
    title?: string;
    state?: string;
    draft?: boolean;
    merged?: boolean;
    html_url?: string;
    created_at?: string;
    updated_at?: string;
    closed_at?: string | null;
    merged_at?: string | null;
    mergeable_state?: string;
    base?: string;
    head?: string;
    head_sha?: string;
  };
  reviews: PRReview[];
  comments: PRComment[];
  review_comments: PRInlineComment[];
  commits: PRCommit[];
  checks: PRCheck[];
};
type QualityFinding = {
  rule_id?: string;
  category?: string;
  osv_id?: string;
  package?: string;
  version?: string;
  ecosystem?: string;
  summary?: string;
  title?: string;
  description?: string;
  message?: string;
  name?: string;
  id?: string;
  severity?: string;
  level?: string;
  confidence?: string;
  source?: string;
  repository?: string;
  file_path?: string;
  line_number?: number;
  evidence?: string;
  remediation?: string;
  caveat?: string;
  confirmed?: boolean;
  reference_url?: string | null;
  fixed_versions?: string[];
};
type Quality = {
  repositories_scanned: number;
  scan_records: number;
  dependencies_observed: number;
  findings_count: number;
  severity: Record<string, number>;
  findings: QualityFinding[];
  updated_at?: string | null;
  note: string;
};
type Props = { apiBaseUrl: string };

async function get<T>(base: string, path: string): Promise<T> {
  const response = await fetch(`${base.replace(/\/$/, "")}${path}`, {
    credentials: "include",
    headers: { "X-Requested-With": "oss-contributor-ai" },
  });
  if (!response.ok) {
    throw new Error(
      response.status === 401
        ? "Reconnect GitHub to view this data."
        : `Request failed (${response.status}).`,
    );
  }
  return response.json() as Promise<T>;
}

function formatTimestamp(value?: string | null): string {
  if (!value) return "Not available";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Not available" : date.toLocaleString();
}

function externalHttpUrl(value?: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function findingTitle(finding: QualityFinding): string {
  return (
    finding.summary ??
    finding.title ??
    finding.name ??
    finding.rule_id ??
    finding.osv_id ??
    finding.id ??
    "Finding"
  );
}

function findingDescription(finding: QualityFinding): string {
  return finding.description ?? finding.message ?? finding.caveat ?? "";
}

function findingSeverityState(finding: QualityFinding): string {
  const raw = (finding.severity ?? finding.level ?? "unknown").trim().toLowerCase();
  if (raw === "moderate" || raw === "medium") return "medium";
  if (raw === "critical" || raw === "high" || raw === "low") return raw;
  const cvss = raw.match(/^cvss_v[34]:\s*(\d+(?:\.\d+)?)/);
  if (!cvss) return "unknown";
  const score = Number(cvss[1]);
  if (!Number.isFinite(score) || score <= 0) return "unknown";
  if (score >= 9) return "critical";
  if (score >= 7) return "high";
  if (score >= 4) return "medium";
  return "low";
}

function findingLocation(finding: QualityFinding): string | null {
  if (!finding.file_path) return null;
  return finding.line_number
    ? `${finding.file_path}:${finding.line_number}`
    : finding.file_path;
}

function userLogin(user?: PRUser | null): string {
  return user?.login || "GitHub user";
}

export default function EngineeringInsights({ apiBaseUrl }: Props) {
  const [repository, setRepository] = useState("");
  const [ownedCi, setOwnedCi] = useState<OwnedCIScan | null>(null);
  const [ownedCiLoading, setOwnedCiLoading] = useState(false);

  const [builds, setBuilds] = useState<Build[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedRun, setSelectedRun] = useState<number | null>(null);
  const [logs, setLogs] = useState("");
  const [selectedPr, setSelectedPr] = useState<PR | null>(null);
  const [prDetail, setPrDetail] = useState<PRDetail | null>(null);
  const [prs, setPrs] = useState<PR[]>([]);
  const [quality, setQuality] = useState<Quality | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [buildLoading, setBuildLoading] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [p, q] = await Promise.all([
        get<{ items: PR[] }>(
          apiBaseUrl,
          "/api/v1/insights/pull-requests?state=all&per_page=30",
        ),
        get<Quality>(apiBaseUrl, "/api/v1/insights/quality"),
      ]);
      setPrs(p.items);
      setQuality(q);
    } catch (e) {
      setError(
        e instanceof Error ? e.message : "Could not load engineering insights.",
      );
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl]);

  const scanOwnedRepositories = async () => {
    setOwnedCiLoading(true);
    setError("");
    try {
      const result = await get<OwnedCIScan>(
        apiBaseUrl,
        "/api/v1/insights/owned-repositories/ci-health/scan?per_repository=5",
      );
      setOwnedCi(result);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not scan owned repository CI health.");
    } finally {
      setOwnedCiLoading(false);
    }
  };

  const loadBuilds = async () => {
    const repositoryName = repository.trim();
    if (!repositoryName) return;
    setBuildLoading(true);
    setError("");
    setBuilds([]);
    setSelectedRun(null);
    setJobs([]);
    setLogs("");
    try {
      const result = await get<{ items: Build[] }>(
        apiBaseUrl,
        `/api/v1/insights/builds?repository=${encodeURIComponent(repositoryName)}&per_page=30`,
      );
      setBuilds(result.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load workflow runs.");
    } finally {
      setBuildLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const loadJobs = async (runId: number) => {
    setSelectedRun(runId);
    setJobs([]);
    setLogs("");
    setError("");
    try {
      const result = await get<{ items: Job[] }>(
        apiBaseUrl,
        `/api/v1/insights/builds/${runId}/jobs?repository=${encodeURIComponent(repository.trim())}`,
      );
      setJobs(result.items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not load workflow jobs.");
    }
  };

  const loadLogs = async (jobId: number) => {
    setLogs("Loading job logs…");
    try {
      const result = await get<{ content: string }>(
        apiBaseUrl,
        `/api/v1/insights/builds/${selectedRun}/jobs/${jobId}/logs?repository=${encodeURIComponent(repository.trim())}`,
      );
      setLogs(result.content);
    } catch (e) {
      setLogs(e instanceof Error ? e.message : "Could not load job logs.");
    }
  };

  const loadPr = async (pr: PR) => {
    const match = pr.repository_url?.match(/repos\/([^/]+)\/([^/]+)$/);
    if (!match) {
      setError("GitHub repository information is missing for this PR.");
      return;
    }
    setSelectedPr(pr);
    setPrDetail(null);
    setDetailLoading(true);
    setError("");
    try {
      const detail = await get<PRDetail>(
        apiBaseUrl,
        `/api/v1/insights/pull-requests/${match[1]}/${match[2]}/${pr.number}`,
      );
      setPrDetail(detail);
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : "Could not load pull request activity.",
      );
    } finally {
      setDetailLoading(false);
    }
  };

  return (
    <section className="workspace-section engineering-insights">
      <div className="section-heading">
        <div>
          <p className="eyebrow">ENGINEERING INTELLIGENCE</p>
          <h2>Builds, contributions &amp; quality</h2>
          <p>
            Read-only GitHub tracking and deterministic scan evidence. AI is not
            required.
          </p>
        </div>
        <button
          type="button"
          className="secondary"
          onClick={() => void refresh()}
          disabled={loading}
        >
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error ? (
        <p className="notice error" role="alert">
          {error}
        </p>
      ) : null}

      <section className="insight-card">
        <div className="section-heading">
          <div>
            <h3>My repositories · CI health</h3>
            <p>
              Scans only repositories owned by your connected GitHub account and checks recent
              GitHub Actions runs on each repository&apos;s default branch.
            </p>
          </div>
          <button
            type="button"
            className="primary"
            onClick={() => void scanOwnedRepositories()}
            disabled={ownedCiLoading}
          >
            {ownedCiLoading ? "Scanning repositories…" : "Scan my repositories"}
          </button>
        </div>
        {ownedCi ? (
          <>
            <p className="insight-meta">
              @{ownedCi.account} · {ownedCi.repositories_scanned} repositories scanned
              {ownedCi.truncated ? ` · capped at ${ownedCi.repository_limit}; run another scan after narrowing repository access` : ""}
            </p>
            <div className="insight-grid">
              {(["failing", "in_progress", "healthy", "no_workflows", "unavailable"] as const).map((state) => (
                <article className="insight-pr-summary" key={state}>
                  <strong>{ownedCi.counts[state] ?? 0}</strong>
                  <p>{state.replace("_", " ")}</p>
                </article>
              ))}
            </div>
            {ownedCi.items.length ? (
              <div className="insight-list">
                {ownedCi.items.map((item) => (
                  <article key={item.repository}>
                    <div className="insight-item-copy">
                      <strong>{item.repository}</strong>
                      <p>
                        {item.default_branch ?? "default branch unavailable"} · {item.state.replace("_", " ")}
                        {item.latest_run?.conclusion ? ` · ${item.latest_run.conclusion}` : ""}
                      </p>
                      <p className="insight-meta">
                        {item.latest_run?.name ?? item.reason ?? "No workflow runs found"}
                        {item.latest_run?.updated_at ? ` · ${formatTimestamp(item.latest_run.updated_at)}` : ""}
                      </p>
                    </div>
                    <div className="insight-actions">
                      {item.latest_run?.html_url ? (
                        <a href={externalHttpUrl(item.latest_run.html_url) ?? undefined} target="_blank" rel="noreferrer">
                          Open latest run
                        </a>
                      ) : null}
                      <button
                        type="button"
                        className="secondary"
                        onClick={() => {
                          setRepository(item.repository);
                          void get<{ items: Build[] }>(
                            apiBaseUrl,
                            `/api/v1/insights/builds?repository=${encodeURIComponent(item.repository)}&per_page=30`,
                          ).then((result) => {
                            setBuilds(result.items);
                            setSelectedRun(null);
                            setJobs([]);
                            setLogs("");
                          }).catch((error: unknown) => {
                            setError(error instanceof Error ? error.message : "Could not load repository builds.");
                          });
                        }}
                      >
                        View history
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            ) : (
              <p className="hint">No personally owned repositories were returned for this GitHub connection.</p>
            )}
          </>
        ) : (
          <p className="hint">Run a scan to see default-branch CI status across your owned repositories.</p>
        )}
      </section>

      <section className="insight-card">
        <h3>GitHub Actions Build Monitor</h3>
        <p>
          Enter a repository you can access to inspect recent workflow runs,
          jobs, individual steps, and logs.
        </p>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void loadBuilds();
          }}
        >
          <label htmlFor="insights-repository">Repository</label>
          <input
            id="insights-repository"
            value={repository}
            onChange={(event) => setRepository(event.target.value)}
            placeholder="owner/repository"
            required
          />
          <button className="primary" type="submit" disabled={loading || buildLoading}>
            {buildLoading ? "Loading builds…" : "Load builds"}
          </button>
        </form>
        {builds.length ? (
          <div className="insight-list">
            {builds.map((run) => (
              <article key={run.id}>
                <div className="insight-item-copy">
                  <strong>{run.name}</strong>
                  <p>
                    {run.branch ?? "default branch"} · {run.status ?? "unknown"}
                    {run.conclusion ? ` · ${run.conclusion}` : ""}
                  </p>
                  <p className="insight-meta">
                    {run.event ? `Event: ${run.event} · ` : ""}
                    {run.run_number ? `Run #${run.run_number} · ` : ""}
                    Updated {formatTimestamp(run.updated_at ?? run.created_at)}
                    {run.run_attempt ? ` · Attempt ${run.run_attempt}` : ""}
                  </p>
                </div>
                <div className="insight-actions">
                  {run.html_url ? (
                    <a href={run.html_url} target="_blank" rel="noreferrer">
                      Open run
                    </a>
                  ) : null}
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => void loadJobs(run.id)}
                  >
                    Jobs &amp; steps
                  </button>
                </div>
              </article>
            ))}
          </div>
        ) : (
          <p className="hint">
            {repository.trim()
              ? "No workflow runs are available for this repository or the repository has not been loaded yet."
              : "Enter a repository and load its recent GitHub Actions runs."}
          </p>
        )}

        {selectedRun !== null ? (
          <div className="insight-detail">
            <h4>Run #{selectedRun} jobs</h4>
            {jobs.length ? (
              jobs.map((job) => (
                <article key={job.id}>
                  <strong>{job.name}</strong>
                  <p>
                    {job.status ?? "unknown"} · {job.conclusion ?? "in progress"}
                  </p>
                  {job.steps?.length ? (
                    <ul>
                      {job.steps.map((step, index) => (
                        <li key={index}>
                          {step.name}: {step.conclusion ?? step.status ?? "unknown"}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="insight-meta">No step details were returned.</p>
                  )}
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => void loadLogs(job.id)}
                  >
                    View logs
                  </button>
                </article>
              ))
            ) : (
              <p className="hint">No jobs are available for this workflow run.</p>
            )}
          </div>
        ) : null}
        {logs ? <pre className="insight-logs">{logs}</pre> : null}
      </section>

      <div className="insight-grid">
        <section className="insight-card">
          <h3>My pull requests</h3>
          <p>
            {prs.length} recent authored PRs
            {prs.length === 30 ? " · showing the latest 30" : ""}
          </p>
          {prs.length ? (
            <div className="insight-list">
              {prs.map((pr) => (
                <article key={pr.number}>
                  <div className="insight-item-copy">
                    <strong>
                      #{pr.number} · {pr.title}
                    </strong>
                    <p>
                      {pr.state} · {pr.comments ?? 0} comments · Updated{" "}
                      {formatTimestamp(pr.updated_at)}
                    </p>
                    {pr.labels?.length ? (
                      <p className="insight-meta">
                        Labels: {pr.labels.join(", ")}
                      </p>
                    ) : null}
                  </div>
                  <div className="insight-actions">
                    <a href={pr.html_url} target="_blank" rel="noreferrer">
                      Open PR
                    </a>
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => void loadPr(pr)}
                    >
                      Activity
                    </button>
                  </div>
                </article>
              ))}
            </div>
          ) : (
            <p className="hint">No authored pull requests were found.</p>
          )}

          {selectedPr ? (
            <div className="insight-detail">
              <h4>
                PR #{selectedPr.number} activity: {selectedPr.title}
              </h4>
              {detailLoading ? (
                <p>Loading pull request activity…</p>
              ) : prDetail ? (
                <>
                  <div className="insight-pr-summary">
                    <p>
                      <span
                        className="insight-state"
                        data-state={
                          prDetail.pull_request.merged
                            ? "merged"
                            : prDetail.pull_request.draft
                              ? "draft"
                              : prDetail.pull_request.state ?? "unknown"
                        }
                      >
                        {prDetail.pull_request.merged
                          ? "Merged"
                          : prDetail.pull_request.draft
                            ? "Draft"
                            : prDetail.pull_request.state ?? "Unknown"}
                      </span>
                      {prDetail.pull_request.base && prDetail.pull_request.head
                        ? ` ${prDetail.pull_request.head} → ${prDetail.pull_request.base}`
                        : ""}
                    </p>
                    <p className="insight-meta">
                      Opened {formatTimestamp(prDetail.pull_request.created_at)} ·
                      Updated {formatTimestamp(prDetail.pull_request.updated_at)}
                      {prDetail.pull_request.merged_at
                        ? ` · Merged ${formatTimestamp(prDetail.pull_request.merged_at)}`
                        : ""}
                    </p>
                    {prDetail.pull_request.head_sha ? (
                      <p className="insight-meta">
                        Head commit: <code>{prDetail.pull_request.head_sha}</code>
                      </p>
                    ) : null}
                    {externalHttpUrl(prDetail.pull_request.html_url) ? (
                      <a
                        href={externalHttpUrl(prDetail.pull_request.html_url) ?? undefined}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Open full pull request
                      </a>
                    ) : null}
                  </div>

                  <h5>Reviews ({prDetail.reviews.length})</h5>
                  {prDetail.reviews.length ? (
                    <div className="insight-feedback-list">
                      {prDetail.reviews.map((review, index) => (
                        <article key={review.id ?? index}>
                          <div className="insight-feedback-heading">
                            <strong>{userLogin(review.user)}</strong>
                            <span>{review.state ?? "Review"}</span>
                            <time>{formatTimestamp(review.submitted_at)}</time>
                          </div>
                          {review.body ? (
                            <p className="insight-feedback-body">{review.body}</p>
                          ) : (
                            <p className="insight-meta">No written review comment.</p>
                          )}
                        </article>
                      ))}
                    </div>
                  ) : (
                    <p className="hint">No submitted reviews were returned.</p>
                  )}

                  <h5>Discussion comments ({prDetail.comments.length})</h5>
                  {prDetail.comments.length ? (
                    <div className="insight-feedback-list">
                      {prDetail.comments.slice(-20).reverse().map((comment, index) => (
                        <article key={comment.id ?? index}>
                          <div className="insight-feedback-heading">
                            <strong>{userLogin(comment.user)}</strong>
                            <time>{formatTimestamp(comment.created_at)}</time>
                          </div>
                          <p className="insight-feedback-body">
                            {comment.body || "Comment has no text."}
                          </p>
                        </article>
                      ))}
                    </div>
                  ) : (
                    <p className="hint">No discussion comments were returned.</p>
                  )}

                  <h5>Inline review comments ({prDetail.review_comments.length})</h5>
                  {prDetail.review_comments.length ? (
                    <div className="insight-feedback-list">
                      {prDetail.review_comments.slice(-30).reverse().map((comment, index) => (
                        <article key={comment.id ?? index}>
                          <div className="insight-feedback-heading">
                            <strong>{userLogin(comment.user)}</strong>
                            <span>
                              {comment.path ?? "Changed file"}
                              {comment.line ?? comment.original_line
                                ? `:${comment.line ?? comment.original_line}`
                                : ""}
                            </span>
                            <time>{formatTimestamp(comment.created_at)}</time>
                          </div>
                          <p className="insight-feedback-body">
                            {comment.body || "Review comment has no text."}
                          </p>
                          {comment.diff_hunk ? (
                            <details className="insight-finding-details">
                              <summary>Show reviewed diff context</summary>
                              <pre className="insight-logs">{comment.diff_hunk}</pre>
                            </details>
                          ) : null}
                          {externalHttpUrl(comment.html_url) ? (
                            <p>
                              <a href={externalHttpUrl(comment.html_url) ?? undefined} target="_blank" rel="noreferrer">
                                Open comment on GitHub
                              </a>
                            </p>
                          ) : null}
                        </article>
                      ))}
                    </div>
                  ) : (
                    <p className="hint">No inline review comments were returned.</p>
                  )}

                  <h5>CI checks ({prDetail.checks.length})</h5>
                  {prDetail.checks.length ? (
                    <ul className="insight-evidence-list">
                      {prDetail.checks.map((check, index) => (
                        <li key={check.id ?? index}>
                          <strong>{check.name ?? "Check"}</strong>:{" "}
                          {check.conclusion ?? check.status ?? "unknown"}
                          {check.completed_at
                            ? ` · ${formatTimestamp(check.completed_at)}`
                            : ""}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="hint">No check runs were returned for the PR head.</p>
                  )}

                  <h5>Recent commits ({prDetail.commits.length})</h5>
                  {prDetail.commits.length ? (
                    <ul className="insight-evidence-list">
                      {prDetail.commits.slice(-20).reverse().map((commit, index) => (
                        <li key={commit.sha ?? index}>
                          {externalHttpUrl(commit.html_url) ? (
                            <a
                              href={externalHttpUrl(commit.html_url) ?? undefined}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {commit.message ?? commit.sha ?? "Commit"}
                            </a>
                          ) : (
                            commit.message ?? commit.sha ?? "Commit"
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="hint">No commits were returned.</p>
                  )}
                </>
              ) : (
                <p className="hint">Pull request activity could not be loaded.</p>
              )}
            </div>
          ) : null}
        </section>

        <section className="insight-card">
          <h3>Code quality &amp; security</h3>
          {quality ? (
            <>
              <div className="insight-stats">
                <strong>
                  {quality.repositories_scanned}
                  <small>repositories scanned</small>
                </strong>
                <strong>
                  {quality.dependencies_observed}
                  <small>dependencies observed</small>
                </strong>
                <strong>
                  {quality.findings_count}
                  <small>findings recorded</small>
                </strong>
              </div>
              <p className="insight-severity-summary">
                {Object.entries(quality.severity)
                  .map(([level, count]) => `${level}: ${count}`)
                  .join(" · ")}
              </p>
              <p className="hint">{quality.note}</p>
              <p className="insight-meta">
                {quality.scan_records} scan records · Last updated{" "}
                {formatTimestamp(quality.updated_at)}
              </p>
              <h4>Findings ({quality.findings.length} shown)</h4>
              {quality.findings.length ? (
                <div className="insight-list insight-findings">
                  {quality.findings.map((finding, index) => {
                    const location = findingLocation(finding);
                    const referenceUrl = externalHttpUrl(finding.reference_url);
                    const title = findingTitle(finding);
                    return (
                      <article
                        key={[
                          finding.source,
                          finding.repository,
                          finding.rule_id,
                          finding.osv_id,
                          location,
                          index,
                        ].join(":")}
                      >
                        <div className="insight-item-copy">
                          <strong>{title}</strong>
                          <p>
                            <span
                              className="insight-state"
                              data-state={findingSeverityState(finding)}
                            >
                              {finding.severity ?? finding.level ?? "Unknown"}
                            </span>
                            {" · "}
                            {finding.source ?? "Scanner"}
                            {finding.confidence ? ` · ${finding.confidence} confidence` : ""}
                            {finding.confirmed === false ? " · Unconfirmed signal" : ""}
                          </p>
                          <p className="insight-meta">
                            {finding.repository ?? "Repository unavailable"}
                            {location ? ` · ${location}` : ""}
                            {finding.category ? ` · ${finding.category}` : ""}
                          </p>
                          {findingDescription(finding) ? (
                            <p>{findingDescription(finding)}</p>
                          ) : null}
                          {finding.evidence || finding.remediation || finding.caveat || finding.fixed_versions?.length ? (
                            <details className="insight-finding-details">
                              <summary>Evidence and remediation</summary>
                              {finding.evidence ? (
                                <p>
                                  <strong>Evidence:</strong> {finding.evidence}
                                </p>
                              ) : null}
                              {finding.remediation ? (
                                <p>
                                  <strong>Suggested remediation:</strong> {finding.remediation}
                                </p>
                              ) : null}
                              {finding.fixed_versions?.length ? (
                                <p>
                                  <strong>Fixed versions:</strong> {finding.fixed_versions.join(", ")}
                                </p>
                              ) : null}
                              {finding.caveat ? (
                                <p>
                                  <strong>Confidence caveat:</strong> {finding.caveat}
                                </p>
                              ) : null}
                            </details>
                          ) : null}
                          {referenceUrl ? (
                            <p>
                              <a href={referenceUrl} target="_blank" rel="noreferrer">
                                Open upstream advisory
                              </a>
                            </p>
                          ) : null}
                        </div>
                      </article>
                    );
                  })}
                </div>
              ) : (
                <p className="hint">
                  No findings are recorded in the available repository context.
                </p>
              )}
            </>
          ) : (
            <p className="hint">No saved scan evidence yet.</p>
          )}
        </section>
      </div>
    </section>
  );
}
