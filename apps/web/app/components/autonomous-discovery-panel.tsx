"use client";

import { useState, type FormEvent } from "react";
import { CSRF_HEADER_NAME, CSRF_HEADER_VALUE, resolveApiBaseUrl } from "../lib/api-client";
import styles from "./autonomous-discovery-panel.module.css";

type Candidate = {
  github_id: number;
  number: number;
  title: string;
  html_url: string;
  repository_full_name: string;
  labels: string[];
  comments: number;
  score: number;
  recommendation: "contribute" | "review" | "skip";
  reasons: string[];
  qualification_error: string | null;
  qualification: {
    readiness_tier: "ready" | "caution" | "avoid";
    competing_prs: { number: number; title: string; html_url: string }[];
  } | null;
};

type ScanResult = {
  query: string;
  searched_count: number;
  qualified_count: number;
  candidates: Candidate[];
  checked_at: string;
};

async function readError(response: Response): Promise<string> {
  const payload = (await response.json().catch(() => null)) as { detail?: unknown } | null;
  return typeof payload?.detail === "string"
    ? payload.detail
    : "The discovery request could not be completed.";
}

export default function AutonomousDiscoveryPanel({
  onSaved,
  embedded = false,
}: {
  onSaved?: () => void;
  /** Render inside the shared Discover surface, without its own card header. */
  embedded?: boolean;
}) {
  const [query, setQuery] = useState("good first issue");
  const [language, setLanguage] = useState("");
  const [result, setResult] = useState<ScanResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [savingIds, setSavingIds] = useState<Set<number>>(() => new Set());
  const [savedIds, setSavedIds] = useState<Set<number>>(() => new Set());
  const [saveError, setSaveError] = useState<Record<number, string>>({});
  const [queueing, setQueueing] = useState(false);
  const [queueMessage, setQueueMessage] = useState("");

  async function scan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setError("");
    setResult(null);
    try {
      const response = await fetch(`${resolveApiBaseUrl()}/api/v1/github/discover`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          [CSRF_HEADER_NAME]: CSRF_HEADER_VALUE,
        },
        body: JSON.stringify({
          query,
          language: language || null,
          limit: 8,
          updated_within_days: 180,
        }),
      });
      if (!response.ok) throw new Error(await readError(response));
      setResult((await response.json()) as ScanResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to discover public issues.");
    } finally {
      setLoading(false);
    }
  }

  async function queueTopCandidate() {
    const candidate = result?.candidates.find((item) => item.recommendation === "contribute");
    if (!candidate) return;
    setQueueing(true);
    setQueueMessage("");
    setError("");
    try {
      const response = await fetch(`${resolveApiBaseUrl()}/api/v1/jobs/discovery`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          [CSRF_HEADER_NAME]: CSRF_HEADER_VALUE,
        },
        body: JSON.stringify({
          query,
          language: language || null,
          limit: 8,
          max_tasks: 1,
          selected_issue_urls: [candidate.html_url],
        }),
      });
      if (!response.ok) throw new Error(await readError(response));
      const job = (await response.json()) as { id: string; status: string };
      setQueueMessage(`Queued job ${job.id.slice(0, 8)}. The worker will re-check the issue before creating a task.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unable to queue this contribution.");
    } finally {
      setQueueing(false);
    }
  }

  async function save(candidate: Candidate) {
    setSavingIds((current) => new Set(current).add(candidate.github_id));
    setSaveError((current) => ({ ...current, [candidate.github_id]: "" }));
    try {
      const response = await fetch(`${resolveApiBaseUrl()}/api/v1/opportunities`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          [CSRF_HEADER_NAME]: CSRF_HEADER_VALUE,
        },
        body: JSON.stringify({
          opportunity_type: "issue",
          github_id: candidate.github_id,
          github_url: candidate.html_url,
          title: candidate.title,
          labels: candidate.labels,
          state: "open",
        }),
      });
      if (!response.ok && response.status !== 409) throw new Error(await readError(response));
      setSavedIds((current) => new Set(current).add(candidate.github_id));
      onSaved?.();
    } catch (err) {
      setSaveError((current) => ({
        ...current,
        [candidate.github_id]: err instanceof Error ? err.message : "Unable to save this issue.",
      }));
    } finally {
      setSavingIds((current) => {
        const next = new Set(current);
        next.delete(candidate.github_id);
        return next;
      });
    }
  }

  return (
    <section
      className={embedded ? `${styles.panel} ${styles.embedded}` : styles.panel}
      aria-label={embedded ? "AI-ranked discovery" : undefined}
      aria-labelledby={embedded ? undefined : "autonomous-discovery-title"}
    >
      {embedded ? null : <div className={styles.header}>
        <div>
          <p className={styles.eyebrow}>AI-ASSISTED DISCOVERY</p>
          <h2 id="autonomous-discovery-title">Find contribution-ready issues</h2>
          <p className={styles.description}>
            Search public GitHub issues, check repository health and competing pull requests,
            then rank the strongest opportunities. No code is run and no PR is opened during discovery.
          </p>
        </div>
        <div className={styles.icon} aria-hidden="true">✳</div>
      </div>}

      <form className={styles.form} onSubmit={scan}>
        <label className={styles.field}>
          <span>What should the agent look for?</span>
          <input value={query} onChange={(event) => setQuery(event.target.value)} minLength={2} maxLength={120} required />
        </label>
        <label className={styles.field}>
          <span>Language <small>Optional</small></span>
          <input value={language} onChange={(event) => setLanguage(event.target.value)} maxLength={40} placeholder="Python, TypeScript…" />
        </label>
        <button className={styles.scanButton} type="submit" disabled={loading || query.trim().length < 2}>
          {loading ? "Scanning GitHub…" : "Scan public issues"}
          <span aria-hidden="true">↗</span>
        </button>
      </form>

      {error && <p className={styles.error} role="alert">{error}</p>}
      {loading && <div className={styles.loading} role="status">Checking open issues, repository activity, licensing and duplicate PRs…</div>}

      {result && (
        <div className={styles.results} aria-live="polite">
          <div className={styles.summary}>
            <strong>{result.candidates.length} opportunities found</strong>
            <span>{result.qualified_count} contribute-ready · {result.searched_count} searched</span>
          </div>
          {result.candidates.some((candidate) => candidate.recommendation === "contribute") && (
            <div className={styles.queueActions}>
              <button type="button" onClick={() => void queueTopCandidate()} disabled={queueing}>
                {queueing ? "Queueing contribution…" : "Queue top issue for contribution"}
              </button>
              {queueMessage && <span role="status">{queueMessage}</span>}
            </div>
          )}
          {result.candidates.map((candidate) => (
            <article className={styles.candidate} key={candidate.github_id}>
              <div className={styles.candidateTop}>
                <div className={styles.repo}>{candidate.repository_full_name} · #{candidate.number}</div>
                <span className={candidate.recommendation === "contribute" ? styles.ready : candidate.recommendation === "skip" ? styles.avoid : styles.review}>
                  {candidate.recommendation === "contribute" ? "Good fit" : candidate.recommendation === "skip" ? "Avoid" : "Review first"}
                </span>
              </div>
              <a className={styles.title} href={candidate.html_url} target="_blank" rel="noreferrer">{candidate.title}</a>
              <div className={styles.meta}>
                <span>Score {candidate.score}/100</span>
                <span>{candidate.comments} comments</span>
                {candidate.labels.slice(0, 3).map((label) => <span className={styles.label} key={label}>{label}</span>)}
              </div>
              <ul className={styles.reasons}>
                {candidate.reasons.map((reason) => <li key={reason}>{reason}</li>)}
              </ul>
              {candidate.qualification?.competing_prs.length ? (
                <p className={styles.warning}>Potential duplicate: {candidate.qualification.competing_prs.map((pr) => (
                  <a key={pr.number} href={pr.html_url} target="_blank" rel="noreferrer">PR #{pr.number}</a>
                ))}</p>
              ) : null}
              {candidate.qualification_error && <p className={styles.warning}>{candidate.qualification_error}</p>}
              <div className={styles.actions}>
                <button type="button" onClick={() => void save(candidate)} disabled={savingIds.has(candidate.github_id) || savedIds.has(candidate.github_id)}>
                  {savedIds.has(candidate.github_id) ? "Saved to opportunities" : savingIds.has(candidate.github_id) ? "Saving…" : "Save opportunity"}
                </button>
                <a href={candidate.html_url} target="_blank" rel="noreferrer">Review issue ↗</a>
              </div>
              {saveError[candidate.github_id] && <p className={styles.error} role="alert">{saveError[candidate.github_id]}</p>}
            </article>
          ))}
          {result.candidates.length === 0 && <p className={styles.empty}>No matching issues. Try a broader query or another language.</p>}
          <p className={styles.disclaimer}>A “Good fit” is a discovery recommendation, not permission to submit a change. Inspect the repository and issue before starting a contribution workflow.</p>
        </div>
      )}
    </section>
  );
}
