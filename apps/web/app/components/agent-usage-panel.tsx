"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

type AgentProfile = { role: string; name: string; enabled: boolean; provider: string | null; model: string | null };
type ModelUsage = {
  id: string;
  agent_role: string;
  provider: string;
  served_provider: string | null;
  requested_model: string | null;
  served_model: string | null;
  prompt_tokens: number | null;
  completion_tokens: number | null;
  total_tokens: number | null;
  cost_usd: number | null;
  cost_source: "provider_reported" | "estimated" | "unknown";
  latency_ms: number;
  status: string;
  fallback_used: boolean;
  attempt_count: number;
  error_code: string | null;
  created_at: string;
};

type AgentRun = {
  id: string;
  role: string;
  status: string;
  provider: string | null;
  model: string | null;
  latency_ms: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  error_code: string | null;
  created_at: string;
};

const number = (value: number) => new Intl.NumberFormat().format(value);
const money = (value: number) => new Intl.NumberFormat(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 4 }).format(value);

export default function AgentUsagePanel({ apiBaseUrl }: { apiBaseUrl: string }) {
  const [profiles, setProfiles] = useState<AgentProfile[]>([]);
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [modelUsage, setModelUsage] = useState<ModelUsage[]>([]);
  const [usageSummary, setUsageSummary] = useState({ requests: 0, total_tokens: 0, reported_cost_usd: 0, completed: 0, failed: 0 });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/ai/agents", { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error("Could not load agent registry.");
      const data = await response.json() as { items: AgentProfile[] };
      const agentProfiles = data.items;
      const usageResponse = await fetch(apiBaseUrl + "/api/v1/ai/agents/usage?limit=100", { credentials: "include", cache: "no-store" });
      if (!usageResponse.ok) throw new Error("Could not load model usage history.");
      const usagePayload = await usageResponse.json() as { summary: typeof usageSummary; items: ModelUsage[] };
      const runResponses = await Promise.all(agentProfiles.map(async profile => {
        const result = await fetch(apiBaseUrl + "/api/v1/ai/agents/" + encodeURIComponent(profile.role) + "/runs", { credentials: "include", cache: "no-store" });
        if (!result.ok) throw new Error("Could not load run history for " + profile.name + ".");
        const payload = await result.json() as { items: AgentRun[] };
        return payload.items;
      }));
      setProfiles(agentProfiles);
      setRuns(runResponses.flat().sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at)));
      setModelUsage(usagePayload.items);
      setUsageSummary(usagePayload.summary);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Agent usage could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const totals = useMemo(() => runs.reduce((result, run) => ({
    executions: result.executions + 1,
    succeeded: result.succeeded + (run.status === "completed" ? 1 : 0),
    failed: result.failed + (run.status === "failed" ? 1 : 0),
    tokens: result.tokens + run.total_tokens,
    cost: result.cost + run.cost_usd,
    latency: result.latency + run.latency_ms,
  }), { executions: 0, succeeded: 0, failed: 0, tokens: 0, cost: 0, latency: 0 }), [runs]);

  const byProvider = useMemo(() => {
    const grouped = new Map<string, { runs: number; tokens: number; cost: number }>();
    for (const run of runs) {
      const key = run.provider ?? "Unknown provider";
      const value = grouped.get(key) ?? { runs: 0, tokens: 0, cost: 0 };
      value.runs += 1;
      value.tokens += run.total_tokens;
      value.cost += run.cost_usd;
      grouped.set(key, value);
    }
    return Array.from(grouped, ([provider, value]) => ({ provider, ...value })).sort((a, b) => b.tokens - a.tokens);
  }, [runs]);

  return (
    <section id="agent-usage" className="discovery" aria-labelledby="agent-usage-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">OBSERVABILITY · PERSISTED RUN RECORDS</p>
          <h2 id="agent-usage-title">Agent Usage & Analytics</h2>
          <p>Usage is owner-scoped and stores model metadata only. Prompts, completions, source code and credentials are never written to the usage ledger. Costs are shown only when the provider reports them.</p>
        </div>
        <button className="auth-button" type="button" onClick={() => void load()} disabled={loading}>{loading ? "Refreshing…" : "Refresh usage"}</button>
      </div>
      {error ? <p className="notice error" role="alert">{error}</p> : null}
      {loading ? <p className="hint" role="status">Loading persisted agent usage…</p> : (
        <>
          <div className="metrics-grid" aria-label="Agent usage totals">
            <article className="metric-card"><span>Recorded runs</span><strong>{number(totals.executions)}</strong></article>
            <article className="metric-card"><span>Tokens consumed</span><strong>{number(totals.tokens)}</strong></article>
            <article className="metric-card"><span>Recorded cost</span><strong>{money(totals.cost)}</strong></article>
            <article className="metric-card"><span>Success rate</span><strong>{totals.executions ? Math.round((totals.succeeded / totals.executions) * 100) + "%" : "—"}</strong></article>
          </div>
          <div className="metrics-grid" aria-label="Recorded model usage">
            <article className="metric-card"><span>Model requests</span><strong>{number(usageSummary.requests)}</strong></article>
            <article className="metric-card"><span>Production & test tokens</span><strong>{number(usageSummary.total_tokens)}</strong></article>
            <article className="metric-card"><span>Provider-reported cost</span><strong>{money(usageSummary.reported_cost_usd)}</strong></article>
            <article className="metric-card"><span>Failed requests</span><strong>{number(usageSummary.failed)}</strong></article>
          </div>
          <div className="search-panel">
            <h3>Recent model requests</h3>
            {modelUsage.length ? <div className="results-list">{modelUsage.slice(0, 30).map(item => <article className="result-card" key={item.id}>
              <div className="result-title"><div><strong>{item.agent_role} · {item.provider}</strong><p>{item.served_model ?? item.requested_model ?? "Model not reported"}{item.served_provider ? " · routed via " + item.served_provider : ""}</p></div><span className="status-pill">{item.status}</span></div>
              <p>{item.total_tokens === null ? "Token usage not reported" : number(item.total_tokens) + " tokens"} · {item.cost_source === "provider_reported" && item.cost_usd !== null ? money(item.cost_usd) + " reported" : "Cost not reported"} · {number(item.latency_ms)} ms · {new Date(item.created_at).toLocaleString()}</p>
              {item.fallback_used ? <p className="hint">Fallback route used ({item.attempt_count} attempts)</p> : null}
              {item.error_code ? <p className="hint">Failure code: {item.error_code}</p> : null}
            </article>)}</div> : <p className="hint">No model requests have been recorded yet. Run an agent test or AI-assisted task to populate this ledger.</p>}
          </div>
          <div className="search-panel">
            <h3>Agent registry</h3>
            <div className="results-list">
              {profiles.map(profile => {
                const agentRuns = runs.filter(run => run.role === profile.role);
                const tokenCount = agentRuns.reduce((sum, run) => sum + run.total_tokens, 0);
                return <article className="result-card" key={profile.role}>
                  <div className="result-title"><div><strong>{profile.name}</strong><p>{profile.role} · {profile.provider ?? "No provider"}{profile.model ? " / " + profile.model : ""}</p></div><span className="status-pill">{profile.enabled ? "Enabled" : "Disabled"}</span></div>
                  <p>{agentRuns.length} recorded runs · {number(tokenCount)} tokens</p>
                </article>;
              })}
            </div>
          </div>
          <div className="search-panel">
            <h3>Usage by provider</h3>
            {byProvider.length ? <div className="results-list">{byProvider.map(item => <article className="result-card" key={item.provider}><div className="result-title"><strong>{item.provider}</strong><span>{item.runs} runs</span></div><p>{number(item.tokens)} tokens · {money(item.cost)}</p></article>)}</div> : <p className="hint">No provider usage has been recorded yet.</p>}
          </div>
          <div className="search-panel">
            <h3>Recent agent executions</h3>
            {runs.length ? <div className="results-list">{runs.slice(0, 30).map(run => <article className="result-card" key={run.id}>
              <div className="result-title"><div><strong>{run.role}</strong><p>{run.provider ?? "Unknown provider"}{run.model ? " · " + run.model : ""}</p></div><span className="status-pill">{run.status}</span></div>
              <p>{number(run.total_tokens)} tokens · {money(run.cost_usd)} · {number(run.latency_ms)} ms · {new Date(run.created_at).toLocaleString()}</p>
              {run.error_code ? <p className="hint">Failure code: {run.error_code}</p> : null}
            </article>)}</div> : <p className="hint">No agent test runs recorded yet. Run a configured agent test from Agent Management to populate this view.</p>}
          </div>
        </>
      )}
    </section>
  );
}
