"use client";

import { useCallback, useEffect, useState } from "react";

type Build = { id: number; name: string; branch?: string; status?: string; conclusion?: string; html_url?: string; created_at?: string };
type Job = { id: number; name: string; status?: string; conclusion?: string; steps?: Array<{name:string;status?:string;conclusion?:string}> };
type PR = { number: number; title: string; state: string; html_url: string; updated_at?: string; comments?: number; repository_url?: string };
type PRDetail = { pull_request: Record<string, unknown>; reviews: Array<Record<string, unknown>>; comments: Array<Record<string, unknown>>; commits: Array<Record<string, unknown>>; checks: Array<Record<string, unknown>> };
type Quality = { repositories_scanned: number; scan_records: number; dependencies_observed: number; findings_count: number; severity: Record<string, number>; findings: Array<Record<string, unknown>>; note: string };
type Props = { apiBaseUrl: string };
async function get<T>(base: string, path: string): Promise<T> {
  const response = await fetch(`${base.replace(/\/$/, "")}${path}`, { credentials: "include", headers: { "X-Requested-With": "oss-contributor-ai" } });
  if (!response.ok) throw new Error(response.status === 401 ? "Reconnect GitHub to view this data." : `Request failed (${response.status}).`);
  return response.json() as Promise<T>;
}
export default function EngineeringInsights({ apiBaseUrl }: Props) {
  const [repository, setRepository] = useState("");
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
  const [detailLoading, setDetailLoading] = useState(false);
  const refresh = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [p, q] = await Promise.all([
        get<{items: PR[]}>(apiBaseUrl, "/api/v1/insights/pull-requests?state=all&per_page=30"),
        get<Quality>(apiBaseUrl, "/api/v1/insights/quality"),
      ]);
      setPrs(p.items); setQuality(q);
      if (repository.trim()) {
        const b = await get<{items: Build[]}>(apiBaseUrl, `/api/v1/insights/builds?repository=${encodeURIComponent(repository.trim())}&per_page=30`);
        setBuilds(b.items);
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load engineering insights."); }
    finally { setLoading(false); }
  }, [apiBaseUrl, repository]);
  useEffect(() => { void refresh(); }, [refresh]);
  const loadJobs = async (runId: number) => {
    setSelectedRun(runId); setJobs([]); setLogs(""); setError("");
    try {
      const result = await get<{items: Job[]}>(apiBaseUrl, `/api/v1/insights/builds/${runId}/jobs?repository=${encodeURIComponent(repository.trim())}`);
      setJobs(result.items);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load workflow jobs."); }
  };
  const loadLogs = async (jobId: number) => {
    setLogs("Loading job logs…");
    try {
      const result = await get<{content: string}>(apiBaseUrl, `/api/v1/insights/builds/${selectedRun}/jobs/${jobId}/logs?repository=${encodeURIComponent(repository.trim())}`);
      setLogs(result.content);
    } catch (e) { setLogs(e instanceof Error ? e.message : "Could not load job logs."); }
  };
  const loadPr = async (pr: PR) => {
    const match = pr.repository_url?.match(/repos\/([^/]+)\/([^/]+)$/);
    if (!match) { setError("GitHub repository information is missing for this PR."); return; }
    setSelectedPr(pr); setPrDetail(null); setDetailLoading(true); setError("");
    try {
      const detail = await get<PRDetail>(apiBaseUrl, `/api/v1/insights/pull-requests/${match[1]}/${match[2]}/${pr.number}`);
      setPrDetail(detail);
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load pull request activity."); }
    finally { setDetailLoading(false); }
  };
  return <section className="workspace-section engineering-insights">
    <div className="section-heading"><div><p className="eyebrow">ENGINEERING INTELLIGENCE</p><h2>Builds, contributions & quality</h2><p>Read-only GitHub tracking and deterministic scan evidence. AI is not required.</p></div><button type="button" className="secondary" onClick={() => void refresh()} disabled={loading}>{loading ? "Refreshing…" : "Refresh"}</button></div>
    {error ? <p className="notice error" role="alert">{error}</p> : null}
    <section className="insight-card"><h3>GitHub Actions Build Monitor</h3><p>Enter a repository you can access to inspect recent workflow runs.</p>
      <form onSubmit={e => { e.preventDefault(); void refresh(); }}><label htmlFor="insights-repository">Repository</label><input id="insights-repository" value={repository} onChange={e => setRepository(e.target.value)} placeholder="owner/repository" required/><button className="primary" type="submit" disabled={loading}>Load builds</button></form>
      {builds.length ? <div className="insight-list">{builds.map(run => <article key={run.id}><div><strong>{run.name}</strong><p>{run.branch ?? "default branch"} · {run.status}{run.conclusion ? ` · ${run.conclusion}` : ""}</p></div><div className="insight-actions">{run.html_url ? <a href={run.html_url} target="_blank" rel="noreferrer">Open run</a> : null}<button type="button" className="secondary" onClick={() => void loadJobs(run.id)}>Jobs & steps</button></div></article>)}</div> : <p className="hint">No runs loaded yet.</p>}
      {selectedRun !== null ? <div className="insight-detail"><h4>Run #{selectedRun} jobs</h4>{jobs.map(job => <article key={job.id}><strong>{job.name}</strong><p>{job.status} · {job.conclusion ?? "in progress"}</p><ul>{job.steps?.map((step,i)=><li key={i}>{step.name}: {step.conclusion ?? step.status}</li>)}</ul><button type="button" className="secondary" onClick={() => void loadLogs(job.id)}>View logs</button></article>)}</div> : null}
      {logs ? <pre className="insight-logs">{logs}</pre> : null}
    </section>
    <div className="insight-grid">
      <section className="insight-card"><h3>My pull requests</h3><p>{prs.length} recent authored PRs</p><div className="insight-list">{prs.map(pr => <article key={pr.number}><div><strong>#{pr.number} · {pr.title}</strong><p>{pr.state} · {pr.comments ?? 0} comments</p></div><div className="insight-actions"><a href={pr.html_url} target="_blank" rel="noreferrer">Open PR</a><button type="button" className="secondary" onClick={() => void loadPr(pr)}>Activity</button></div></article>)}</div>
        {selectedPr ? <div className="insight-detail"><h4>PR #{selectedPr.number} activity</h4>{detailLoading ? <p>Loading activity…</p> : prDetail ? <><p>Reviews: {prDetail.reviews.length} · Comments: {prDetail.comments.length} · Commits: {prDetail.commits.length} · Checks: {prDetail.checks.length}</p><h5>Reviews</h5><ul>{prDetail.reviews.map((r,i)=><li key={i}>{String(r.state ?? "Review")} — {String(r.user && typeof r.user === "object" ? (r.user as Record<string,unknown>).login ?? "Contributor" : "Contributor")}</li>)}</ul><h5>CI checks</h5><ul>{prDetail.checks.map((c,i)=><li key={i}>{String(c.name)}: {String(c.conclusion ?? c.status)}</li>)}</ul><h5>Recent commits</h5><ul>{prDetail.commits.map((c,i)=><li key={i}>{String(c.message ?? c.sha)}</li>)}</ul></> : null}</div> : null}
      </section>
      <section className="insight-card"><h3>Code quality & security</h3>{quality ? <><div className="insight-stats"><strong>{quality.repositories_scanned}<small> repositories</small></strong><strong>{quality.dependencies_observed}<small> dependencies</small></strong><strong>{quality.findings_count}<small> findings</small></strong></div><p>{Object.entries(quality.severity).map(([k,v]) => `${k}: ${v}`).join(" · ")}</p><p className="hint">{quality.note}</p><h4>Findings</h4><div className="insight-list">{quality.findings.map((finding,i)=><article key={i}><div><strong>{String(finding.title ?? finding.id ?? finding.name ?? "Finding")}</strong><p>{String(finding.severity ?? finding.level ?? "Unknown")} · {String(finding.source ?? "Scanner")} · {String(finding.repository ?? "")}</p><p>{String(finding.description ?? finding.message ?? "")}</p></div></article>)}</div></> : <p className="hint">No saved scan evidence yet.</p>}</section>
    </div>
  </section>;
}
