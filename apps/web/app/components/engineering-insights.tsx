"use client";

import { useCallback, useEffect, useState } from "react";

type Build = { id: number; name: string; branch?: string; status?: string; conclusion?: string; html_url?: string; created_at?: string };
type PR = { number: number; title: string; state: string; html_url: string; updated_at?: string; comments?: number };
type Quality = { repositories_scanned: number; scan_records: number; dependencies_observed: number; findings_count: number; severity: Record<string, number>; findings: Array<Record<string, unknown>>; note: string };
const API = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/$/, "");
async function get<T>(path: string): Promise<T> {
  const response = await fetch(`${API}${path}`, { credentials: "include", headers: { "X-Requested-With": "oss-contributor-ai" } });
  if (!response.ok) throw new Error(response.status === 401 ? "Reconnect GitHub to view this data." : `Request failed (${response.status}).`);
  return response.json() as Promise<T>;
}

export default function EngineeringInsights() {
  const [repository, setRepository] = useState("");
  const [builds, setBuilds] = useState<Build[]>([]);
  const [prs, setPrs] = useState<PR[]>([]);
  const [quality, setQuality] = useState<Quality | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const refresh = useCallback(async () => {
    setLoading(true); setError("");
    try {
      const [p, q] = await Promise.all([
        get<{items: PR[]}>("/api/v1/insights/pull-requests?state=all&per_page=30"),
        get<Quality>("/api/v1/insights/quality"),
      ]);
      setPrs(p.items); setQuality(q);
      if (repository.trim()) {
        const b = await get<{items: Build[]}>(`/api/v1/insights/builds?repository=${encodeURIComponent(repository.trim())}&per_page=30`);
        setBuilds(b.items);
      }
    } catch (e) { setError(e instanceof Error ? e.message : "Could not load engineering insights."); }
    finally { setLoading(false); }
  }, [repository]);
  useEffect(() => { void refresh(); }, [refresh]);
  return <section className="workspace-section engineering-insights">
    <div className="section-heading"><div><p className="eyebrow">ENGINEERING INTELLIGENCE</p><h2>Builds, contributions & quality</h2><p>Read-only GitHub tracking and deterministic scan evidence. AI is not required.</p></div><button type="button" className="secondary" onClick={() => void refresh()} disabled={loading}>{loading ? "Refreshing…" : "Refresh"}</button></div>
    {error ? <p className="notice error" role="alert">{error}</p> : null}
    <section className="insight-card"><h3>GitHub Actions Build Monitor</h3><p>Enter a repository you can access to inspect recent workflow runs.</p><form onSubmit={e => { e.preventDefault(); void refresh(); }}><label htmlFor="insights-repository">Repository</label><input id="insights-repository" value={repository} onChange={e => setRepository(e.target.value)} placeholder="owner/repository" required/><button className="primary" type="submit" disabled={loading}>Load builds</button></form>
      {builds.length ? <div className="insight-list">{builds.map(run => <article key={run.id}><div><strong>{run.name}</strong><p>{run.branch ?? "default branch"} · {run.status}{run.conclusion ? ` · ${run.conclusion}` : ""}</p></div>{run.html_url ? <a href={run.html_url} target="_blank" rel="noreferrer">Open run</a> : null}</article>)}</div> : <p className="hint">No runs loaded yet.</p>}
    </section>
    <div className="insight-grid"><section className="insight-card"><h3>My pull requests</h3><p>{prs.length} recent authored PRs</p><div className="insight-list">{prs.map(pr => <article key={pr.number}><div><strong>#{pr.number} · {pr.title}</strong><p>{pr.state} · {pr.comments ?? 0} comments</p></div><a href={pr.html_url} target="_blank" rel="noreferrer">Open PR</a></article>)}</div></section>
    <section className="insight-card"><h3>Code quality & security</h3>{quality ? <><div className="insight-stats"><strong>{quality.repositories_scanned}<small> repositories</small></strong><strong>{quality.dependencies_observed}<small> dependencies</small></strong><strong>{quality.findings_count}<small> findings</small></strong></div><p>{Object.entries(quality.severity).map(([k,v]) => `${k}: ${v}`).join(" · ")}</p><p className="hint">{quality.note}</p></> : <p className="hint">No saved scan evidence yet.</p>}</section></div>
  </section>;
}
