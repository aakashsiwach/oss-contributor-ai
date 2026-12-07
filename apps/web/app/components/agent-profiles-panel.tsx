"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

type Provider = string;
type ProviderStatus = {
  provider: Provider;
  configured: boolean;
  enabled: boolean;
  selected_model: string;
  last_validation_status: string;
};
type AgentProfile = {
  role: string;
  name: string;
  description: string;
  supported_tools: string[];
  configured: boolean;
  enabled: boolean;
  provider: Provider | null;
  model: string | null;
  instructions: string;
  allowed_tools: string[];
  context_budget: number;
  max_output_tokens: number;
  max_wall_seconds: number;
  max_cost_usd: number;
  fallback_enabled: boolean;
  fallback_agent: "mini-swe-agent" | "openhands";
  autonomy_policy: "review_before_submit" | "autonomous_pr_submission";
};
type AgentRun = {
  id: string;
  status: string;
  provider: string | null;
  model: string | null;
  latency_ms: number;
  total_tokens: number;
  cost_usd: number;
  error_code: string | null;
  created_at: string;
};
type FormState = {
  enabled: boolean;
  provider: Provider | "";
  model: string;
  instructions: string;
  allowed_tools: string[];
  context_budget: number;
  max_output_tokens: number;
  max_wall_seconds: number;
  max_cost_usd: number;
  fallback_enabled: boolean;
  autonomy_policy: "review_before_submit" | "autonomous_pr_submission";
};

const csrf = { "X-Requested-With": "oss-contributor-ai" };
function toFormState(profile?: AgentProfile): FormState {
  if (!profile) return { ...defaults, allowed_tools: [] };

  return {
    enabled: profile.enabled,
    provider: profile.provider ?? "",
    model: profile.model ?? "",
    instructions: profile.instructions,
    allowed_tools: [...profile.allowed_tools],
    context_budget: profile.context_budget,
    max_output_tokens: profile.max_output_tokens,
    max_wall_seconds: profile.max_wall_seconds,
    max_cost_usd: profile.max_cost_usd,
    fallback_enabled: profile.fallback_enabled,
    fallback_agent: profile.fallback_agent || "openhands",
    autonomy_policy: profile.autonomy_policy,
  };
}

const defaults: FormState = {
  enabled: false,
  provider: "",
  model: "",
  instructions: "",
  allowed_tools: [],
  context_budget: 16000,
  max_output_tokens: 2048,
  max_wall_seconds: 60,
  max_cost_usd: 1,
  fallback_enabled: false,
  fallback_agent: "openhands",
  autonomy_policy: "review_before_submit",
};

export default function AgentProfilesPanel({
  apiBaseUrl,
}: {
  apiBaseUrl: string;
}) {
  const [profiles, setProfiles] = useState<AgentProfile[]>([]);
  const [providers, setProviders] = useState<ProviderStatus[]>([]);
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [role, setRole] = useState("coding");
  const [form, setForm] = useState<FormState>(defaults);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [outputPreview, setOutputPreview] = useState("");

  const current = useMemo(
    () => profiles.find(profile => profile.role === role),
    [profiles, role],
  );

  const load = useCallback(async () => {
    const [agentResponse, providerResponse, runResponse] = await Promise.all([
      fetch(apiBaseUrl + "/api/v1/ai/agents", { credentials: "include" }),
      fetch(apiBaseUrl + "/api/v1/ai/providers", { credentials: "include" }),
      fetch(apiBaseUrl + "/api/v1/ai/agents/" + encodeURIComponent(role) + "/runs", { credentials: "include" }),
    ]);
    if (!agentResponse.ok || !providerResponse.ok || !runResponse.ok) {
      throw new Error("Could not load agent profiles or provider settings.");
    }
    const agentData = await agentResponse.json() as { items: AgentProfile[] };
    const providerData = await providerResponse.json() as { items: ProviderStatus[] };
    const runData = await runResponse.json() as { items: AgentRun[] };
    setProfiles(agentData.items);
    setProviders(providerData.items);
    setRuns(runData.items);
    setForm(toFormState(agentData.items.find(profile => profile.role === role)));
  }, [apiBaseUrl, role]);

  useEffect(() => {
    void load().catch((error: Error) => setMessage(error.message));
    const refreshAfterSetup = () => {
      void load().catch((error: Error) => setMessage(error.message));
    };
    window.addEventListener("oss-contributor-ai:setup-updated", refreshAfterSetup);
    return () => {
      window.removeEventListener("oss-contributor-ai:setup-updated", refreshAfterSetup);
    };
  }, [load]);

  function selectRole(nextRole: string) {
    setRole(nextRole);
    setOutputPreview("");
    setForm(toFormState(profiles.find(item => item.role === nextRole)));
  }

  function updateForm(patch: Partial<FormState>) {
    setForm(previous => ({ ...previous, ...patch }));
  }

  function chooseProvider(nextProvider: Provider | "") {
    const saved = providers.find(item => item.provider === nextProvider);
    updateForm({
      provider: nextProvider,
      model: saved?.selected_model || "",
    });
  }

  function toggleTool(tool: string) {
    const selected = new Set(form.allowed_tools);
    if (selected.has(tool)) selected.delete(tool);
    else selected.add(tool);
    updateForm({ allowed_tools: Array.from(selected) });
  }

  async function saveProfile() {
    setBusy(true);
    setMessage("");
    setOutputPreview("");
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/ai/agents/" + role, {
        method: "PUT",
        credentials: "include",
        headers: { ...csrf, "Content-Type": "application/json" },
        body: JSON.stringify({
          ...form,
          provider: form.provider || null,
          model: form.provider ? form.model : null,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Could not save this agent profile.");
      await load();
      setMessage("Agent profile saved.");
      window.dispatchEvent(new Event("oss-contributor-ai:setup-updated"));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Profile save failed.");
    } finally {
      setBusy(false);
    }
  }

  async function testRun() {
    setBusy(true);
    setMessage("");
    setOutputPreview("");
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/ai/agents/" + role + "/test-run", {
        method: "POST",
        credentials: "include",
        headers: csrf,
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Agent test run failed.");
      setOutputPreview(data.output_preview || "");
      setMessage("Test run completed. No tools or repository writes were executed.");
      await load();
      window.dispatchEvent(new Event("oss-contributor-ai:setup-updated"));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Agent test run failed.");
      await load().catch(() => undefined);
    } finally {
      setBusy(false);
    }
  }

  const readyProviders = providers.filter(
    item => item.enabled && item.configured && item.last_validation_status === "valid",
  );

  return (
    <section id="agent-profiles" className="discovery" aria-labelledby="agent-profiles-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">AGENT CONFIGURATION</p>
          <h2 id="agent-profiles-title">Agent Profiles</h2>
          <p>Assign a user-owned model, bounded instructions and a role-specific tool allowlist to each agent.</p>
        </div>
      </div>
      <div className="search-panel">
        <div className="search-controls">
          <label className="control-group">
            Agent role
            <select value={role} onChange={event => selectRole(event.target.value)}>
              {profiles.map(profile => (
                <option key={profile.role} value={profile.role}>{profile.name}</option>
              ))}
            </select>
          </label>
          <label className="control-group">
            Model provider
            <select
              value={form.provider}
              onChange={event => chooseProvider(event.target.value as Provider | "")}
            >
              <option value="">Select a connected provider</option>
              {readyProviders.map(item => (
                <option key={item.provider} value={item.provider}>{item.provider}</option>
              ))}
            </select>
          </label>
          <label className="control-group">
            Model ID
            <input
              value={form.model}
              onChange={event => updateForm({ model: event.target.value })}
              placeholder="provider/model-id"
            />
          </label>
          <label className="control-group">
            <span>Enabled</span>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={event => updateForm({ enabled: event.target.checked })}
            />
          </label>
          <label className="control-group">
            <span>Allow fallback model provider</span>
            <input
              type="checkbox"
              checked={form.fallback_enabled}
              onChange={event => updateForm({ fallback_enabled: event.target.checked })}
            />
          </label>
          {role === "coding" && (
            <label className="control-group">
              Fallback coding agent
              <select value={form.fallback_agent} onChange={event => updateForm({ fallback_agent: event.target.value as FormState["fallback_agent"] })}>
                <option value="openhands">OpenHands</option>
                <option value="mini-swe-agent">Mini-SWE-Agent</option>
              </select>
              <span className="hint">Used only when the primary coding agent encounters a retryable execution failure.</span>
            </label>
          )}
        </div>
        {role === "coding" && (
          <label className="control-group">
            Contribution submission policy
            <select
              value={form.autonomy_policy}
              onChange={event => updateForm({
                autonomy_policy: event.target.value as FormState["autonomy_policy"],
              })}
            >
              <option value="review_before_submit">
                Wait for my review before submitting PRs
              </option>
              <option value="autonomous_pr_submission">
                Automatically submit validated PRs (never merge)
              </option>
            </select>
            <span className="hint">
              Automatic submission only occurs after qualification, isolated development,
              successful validation, and server-side policy checks. Pull requests are never auto-merged.
            </span>
          </label>
        )}
        <label className="control-group">
          Role instructions
          <textarea
            value={form.instructions}
            onChange={event => updateForm({ instructions: event.target.value })}
            maxLength={4000}
            rows={4}
            placeholder="Add role-specific guidance. Platform safety rules always take precedence."
          />
        </label>
        <div>
          <strong>Allowed capabilities</strong>
          <p className="hint">For the active Coding profile, repository.read and sandbox.write gate the single-agent workflow. Other specialist roles are reserved for future multi-agent orchestration. This profile test does not execute tools.</p>
          <div className="search-controls">
            {(current?.supported_tools || []).map(tool => (
              <label className="control-group" key={tool}>
                <span>{tool}</span>
                <input
                  type="checkbox"
                  checked={form.allowed_tools.includes(tool)}
                  onChange={() => toggleTool(tool)}
                />
              </label>
            ))}
          </div>
        </div>
        <div className="search-controls">
          <label className="control-group">
            Context budget (tokens)
            <input type="number" min={1024} max={65536} value={form.context_budget} onChange={event => updateForm({ context_budget: Number(event.target.value) })} />
          </label>
          <label className="control-group">
            Output tokens
            <input type="number" min={1} max={8192} value={form.max_output_tokens} onChange={event => updateForm({ max_output_tokens: Number(event.target.value) })} />
          </label>
          <label className="control-group">
            Time limit (seconds)
            <input type="number" min={1} max={300} value={form.max_wall_seconds} onChange={event => updateForm({ max_wall_seconds: Number(event.target.value) })} />
          </label>
          <label className="control-group">
            Cost limit (USD)
            <input type="number" min={0} max={25} step={0.01} value={form.max_cost_usd} onChange={event => updateForm({ max_cost_usd: Number(event.target.value) })} />
          </label>
        </div>
        <div className="search-controls">
          <button className="search-button" type="button" disabled={busy} onClick={() => void saveProfile()}>
            {busy ? "Saving…" : "Save profile"}
          </button>
          <button className="remove-button" type="button" disabled={busy || !current?.configured || !current.enabled} onClick={() => void testRun()}>
            Test agent
          </button>
        </div>
        {message ? <p role="status" className="hint">{message}</p> : null}
        {outputPreview ? <pre className="hint">{outputPreview}</pre> : null}
      </div>
      <div className="results-list">
        <strong>Recent test runs</strong>
        {runs.length === 0 ? <p className="hint">No test runs recorded for this role.</p> : runs.map(run => (
          <article className="result-card" key={run.id}>
            <strong>{run.status}</strong>
            <p>{run.provider || "—"} · {run.model || "—"} · {run.total_tokens} tokens · {run.latency_ms} ms</p>
            {run.error_code ? <p className="hint">{run.error_code}</p> : null}
          </article>
        ))}
      </div>
    </section>
  );
}
