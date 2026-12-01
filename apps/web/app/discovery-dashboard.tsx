"use client";

import { FormEvent, useState } from "react";

type Repository = {
  id: number;
  full_name: string;
  description: string | null;
  html_url: string;
  language: string | null;
  stargazers_count: number;
  open_issues_count: number;
  updated_at: string | null;
};

type Issue = {
  id: number;
  number: number;
  title: string;
  html_url: string;
  state: string;
  repository_url: string;
  labels: string[];
  comments: number;
  updated_at: string | null;
};

type SearchResult<T> = { total_count: number; items: T[] };

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

export default function DiscoveryDashboard() {
  const [mode, setMode] = useState<"repositories" | "issues">("issues");
  const [query, setQuery] = useState("good first issue");
  const [repositories, setRepositories] = useState<Repository[]>([]);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  async function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setRepositories([]);
    setIssues([]);
    try {
      const response = await fetch(
        `${API_BASE}/api/v1/github/${mode}?q=${encodeURIComponent(query)}&per_page=10`,
        { cache: "no-store" },
      );
      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        throw new Error(payload?.detail || `Search failed (${response.status})`);
      }
      const result: SearchResult<Repository | Issue> = await response.json();
      setTotal(result.total_count);
      if (mode === "repositories") setRepositories(result.items as Repository[]);
      else setIssues(result.items as Issue[]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to reach the API.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <section className="discovery" aria-labelledby="discovery-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">STAGE 1 · LIVE DISCOVERY</p>
          <h2 id="discovery-title">Find your next contribution</h2>
          <p>Search public GitHub repositories and open issues. Results are read-only.</p>
        </div>
        <span className="api-note">API: {API_BASE}</span>
      </div>

      <div className="search-panel">
        <div className="tabs" role="group" aria-label="Search type">
          <button type="button" className={mode === "issues" ? "tab active" : "tab"} onClick={() => { setMode("issues"); setQuery("good first issue"); setError(""); }}>Open issues</button>
          <button type="button" className={mode === "repositories" ? "tab active" : "tab"} onClick={() => { setMode("repositories"); setQuery("language:python stars:>100"); setError(""); }}>Repositories</button>
        </div>
        <form className="search-form" onSubmit={handleSearch}>
          <label className="sr-only" htmlFor="discovery-query">GitHub search query</label>
          <input id="discovery-query" value={query} onChange={(event) => setQuery(event.target.value)} minLength={2} maxLength={200} required placeholder="Try good first issue, language:python..." />
          <button className="search-button" type="submit" disabled={loading}>{loading ? "Searching…" : "Search GitHub"}</button>
        </form>
        <p className="hint">Examples: <button type="button" onClick={() => setQuery("good first issue")}>good first issue</button> · <button type="button" onClick={() => setQuery("help wanted language:javascript")}>help wanted language:javascript</button> · <button type="button" onClick={() => setQuery("language:python stars:>500")}>popular Python repos</button></p>
      </div>

      {error && <p className="notice error" role="alert">{error}. Make sure the FastAPI service is running and NEXT_PUBLIC_API_BASE_URL points to it.</p>}
      {total > 0 && <p className="result-count">Showing {mode === "issues" ? issues.length : repositories.length} of {total.toLocaleString()} matching results (GitHub search total).</p>}
      {!loading && !error && total === 0 && repositories.length === 0 && issues.length === 0 && <p className="empty-state">Run a search to explore contribution opportunities.</p>}
      {loading && <p className="empty-state" aria-live="polite">Searching GitHub…</p>}

      <div className="results-list">
        {mode === "repositories" && repositories.map((repo) => (
          <article className="result-card" key={repo.id}>
            <div className="result-title"><a href={repo.html_url} target="_blank" rel="noreferrer">{repo.full_name}</a><span>{repo.language || "Language not specified"}</span></div>
            <p>{repo.description || "No description provided."}</p>
            <div className="result-meta"><span>★ {repo.stargazers_count.toLocaleString()}</span><span>{repo.open_issues_count.toLocaleString()} open issues</span><span>Updated {repo.updated_at ? new Date(repo.updated_at).toLocaleDateString() : "unknown"}</span></div>
          </article>
        ))}
        {mode === "issues" && issues.map((issue) => (
          <article className="result-card" key={issue.id}>
            <div className="result-title"><a href={issue.html_url} target="_blank" rel="noreferrer">{issue.title}</a><span>#{issue.number}</span></div>
            <p>{issue.repository_url.replace("https://api.github.com/repos/", "")}</p>
            <div className="labels">{issue.labels.map((label) => <span key={label}>{label}</span>)}</div>
            <div className="result-meta"><span>{issue.comments} comments</span><span>Updated {issue.updated_at ? new Date(issue.updated_at).toLocaleDateString() : "unknown"}</span></div>
          </article>
        ))}
      </div>
    </section>
  );
}
