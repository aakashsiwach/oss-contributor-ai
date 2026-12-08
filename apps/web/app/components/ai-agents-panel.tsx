"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import AgentProfilesPanel from "./agent-profiles-panel";

type Provider = string;
type ProviderDefinition = { id: Provider; label: string; requires_api_key: boolean; key_placeholder: string; default_model: string; description: string };
type CatalogItem = { id: string; name: string; free?: boolean | null; context_length?: number | null };
type ProviderStatus = {
  provider: Provider;
  configured: boolean;
  enabled: boolean;
  selected_model: string;
  priority: number;
  key_hint?: string | null;
  last_validation_status: string;
  last_validated_at?: string | null;
  base_url?: string | null;
};
type ProviderDiagnosticItem = {
  provider: Provider;
  label: string;
  model: string;
  status: string;
  code: string;
  detail: string;
};
type ProviderDiagnostics = {
  status: string;
  code: string;
  detail: string;
  items: ProviderDiagnosticItem[];
};

const csrf = { "X-Requested-With": "oss-contributor-ai" };

export default function AIAgentsPanel({ apiBaseUrl = "http://localhost:8000" }: { apiBaseUrl?: string }) {
  const [items, setItems] = useState<ProviderStatus[]>([]);
  const [diagnostics, setDiagnostics] = useState<ProviderDiagnostics | null>(null);
  const [registry, setRegistry] = useState<ProviderDefinition[]>([]);
  const [provider, setProvider] = useState<Provider>("openrouter");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("openai/gpt-4o-mini");
  const [priority, setPriority] = useState(0);
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const agentSettingsRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    const openAgentSettings = () => {
      const settings = agentSettingsRef.current;
      if (!settings) return;
      settings.open = true;
      window.requestAnimationFrame(() => {
        document.getElementById("agent-profiles")?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    };
    window.addEventListener("oss-contributor-ai:configure-agent", openAgentSettings);
    return () => window.removeEventListener("oss-contributor-ai:configure-agent", openAgentSettings);
  }, []);

  const load = useCallback(async () => {
    const [response, registryResponse, diagnosticsResponse] = await Promise.all([
      fetch(apiBaseUrl + "/api/v1/ai/providers", { credentials: "include" }),
      fetch(apiBaseUrl + "/api/v1/ai/providers/registry", { credentials: "include" }),
      fetch(apiBaseUrl + "/api/v1/ai/providers/diagnostics", { credentials: "include" }),
    ]);
    if (!response.ok || !registryResponse.ok) throw new Error("Could not load provider registry and connections.");
    const data = await response.json() as { items: ProviderStatus[] };
    const registryData = await registryResponse.json() as { items: ProviderDefinition[] };
    const diagnosticsData = diagnosticsResponse.ok
      ? await diagnosticsResponse.json() as ProviderDiagnostics
      : {
          status: "error",
          code: "AI_DIAGNOSTICS_UNAVAILABLE",
          detail: "Live provider diagnostics endpoint is unavailable in this API deployment.",
          items: [],
        };
    setItems(data.items);
    setDiagnostics(diagnosticsData);
    setRegistry(registryData.items);
    if (!registryData.items.some(item => item.id === provider) && registryData.items[0]) setProvider(registryData.items[0].id);
  }, [apiBaseUrl]);

  useEffect(() => { void load().catch((error: Error) => setMessage(error.message)); }, [load]);

  function selectProvider(nextProvider: Provider) {
    setProvider(nextProvider);
    const current = items.find(item => item.provider === nextProvider);
    if (current) {
      setModel(current.selected_model);
      setPriority(current.priority);
      setBaseUrl(current.base_url || "");
    } else {
      setModel(registry.find(item => item.id === nextProvider)?.default_model ?? "");
      setPriority(100);
      setBaseUrl("");
    }
  }

  useEffect(() => {
    const configured = items.some(item => item.provider === provider && item.configured && item.enabled);
    if (!configured) { setCatalog([]); return; }
    let cancelled = false;
    setCatalogLoading(true);
    fetch(apiBaseUrl + "/api/v1/ai/providers/" + provider + "/models", { credentials: "include" })
      .then(async response => {
        if (!response.ok) throw new Error("Model catalog unavailable. Check the provider connection.");
        return response.json() as Promise<{ items: CatalogItem[] }>;
      })
      .then(data => { if (!cancelled) setCatalog(data.items); })
      .catch((error: Error) => { if (!cancelled) setMessage(error.message); })
      .finally(() => { if (!cancelled) setCatalogLoading(false); });
    return () => { cancelled = true; };
  }, [apiBaseUrl, items, provider]);

  async function previewModels() {
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/ai/providers/" + provider + "/models/preview", {
        method: "POST",
        credentials: "include",
        headers: { ...csrf, "Content-Type": "application/json" },
        body: JSON.stringify({
          api_key: apiKey || undefined,
          base_url: provider === "ollama" || provider === "freellmapi" ? baseUrl : undefined,
        }),
      });
      const payload = await response.json() as { items?: CatalogItem[]; detail?: string };
      if (!response.ok) throw new Error(payload.detail || "Could not load provider models.");
      const models = payload.items ?? [];
      if (!models.length) throw new Error("The provider returned an empty model catalog.");
      setCatalog(models);
      if (!models.some(item => item.id === model)) setModel(models[0].id);
      setMessage("Loaded " + models.length + " models. Select one, then save and test the connection.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not load provider models.");
    } finally {
      setBusy(false);
    }
  }

  async function saveAndValidate() {
    setBusy(true); setMessage("");
    try {
      const body = {
        provider,
        api_key: apiKey || undefined,
        base_url: provider === "ollama" || provider === "freellmapi" ? baseUrl : undefined,
        selected_model: model,
        priority,
        enabled: true,
      };
      const saved = await fetch(apiBaseUrl + "/api/v1/ai/providers/" + provider, {
        method: "PUT", credentials: "include", headers: { ...csrf, "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!saved.ok) throw new Error((await saved.json()).detail || "Could not save provider.");
      const validated = await fetch(apiBaseUrl + "/api/v1/ai/providers/" + provider + "/validate", {
        method: "POST", credentials: "include", headers: csrf,
      });
      if (!validated.ok) throw new Error((await validated.json()).detail || "Provider validation failed.");
      setApiKey("");
      const agentTest = await fetch(apiBaseUrl + "/api/v1/ai/agents/coding/test-run", {
        method: "POST",
        credentials: "include",
        headers: csrf,
      });
      const agentTestData = await agentTest.json();
      if (!agentTest.ok) {
        throw new Error(
          agentTestData.detail ||
            "Provider validated, but the automatically configured Coding agent test failed.",
        );
      }
      await load();
      setMessage("Provider validated. The default Coding agent is configured and tested.");
      window.dispatchEvent(new Event("oss-contributor-ai:setup-updated"));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Provider setup failed.");
    } finally { setBusy(false); }
  }

  async function setProviderEnabled(item: ProviderStatus, enabled: boolean) {
    setBusy(true);
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/ai/providers/" + item.provider, {
        method: "PUT",
        credentials: "include",
        headers: { ...csrf, "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: item.provider,
          base_url: item.base_url || undefined,
          selected_model: item.selected_model,
          priority: item.priority,
          enabled,
        }),
      });
      if (!response.ok) throw new Error("Could not update provider state.");
      await load();
      setMessage(`${item.provider} connection ${enabled ? "enabled" : "disabled"}.`);
      window.dispatchEvent(new Event("oss-contributor-ai:setup-updated"));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Provider update failed.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(target: Provider) {
    setBusy(true);
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/ai/providers/" + target, { method: "DELETE", credentials: "include", headers: csrf });
      if (!response.ok) throw new Error("Could not remove provider.");
      await load(); setMessage(`${target} connection removed.`);
      window.dispatchEvent(new Event("oss-contributor-ai:setup-updated"));
    } catch (error) { setMessage(error instanceof Error ? error.message : "Remove failed."); }
    finally { setBusy(false); }
  }

  return (
    <>
      <section id="ai-agents" className="discovery" aria-labelledby="ai-agents-title">
      <div className="section-heading">
        <div><p className="eyebrow">PERSONAL MODEL WORKSPACE</p><h2 id="ai-agents-title">AI Agents & Models</h2>
          <p>Connect your own inference providers. Credentials are stored per account and never displayed again.</p></div>
      </div>
      <div className="search-panel">
        <div className="tabs" role="tablist" aria-label="AI provider">
          {registry.map(item => <button type="button" key={item.id} className={provider === item.id ? "tab active" : "tab"} onClick={() => selectProvider(item.id)}>{item.label}</button>)}
        </div>
        <div className="search-controls">
          {registry.find(item => item.id === provider)?.requires_api_key ? <label className="control-group">{provider === "bedrock" ? "AWS credentials (JSON)" : "API key / credentials"} <input type="password" autoComplete="new-password" value={apiKey} onChange={e => setApiKey(e.target.value)} placeholder={registry.find(item => item.id === provider)?.key_placeholder ?? "Provider credentials"} />{provider === "bedrock" ? <span className="hint">Use access_key_id, secret_access_key, region, and optional session_token. Prefer temporary IAM credentials.</span> : null}</label> : null}
          {provider === "ollama" || provider === "freellmapi" ? <label className="control-group">Provider endpoint URL <input value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder={provider === "freellmapi" ? "https://gateway.example.com/v1" : "https://ollama.example.com"} />{provider === "freellmapi" ? <span className="hint">Use a public HTTPS endpoint reachable by the OSSAI API, ending in /v1. Localhost and private-network URLs are blocked.</span> : null}</label> : null}
          <button className="auth-button" type="button" disabled={busy || ((provider === "ollama" || provider === "freellmapi") && !baseUrl) || (Boolean(registry.find(item => item.id === provider)?.requires_api_key) && !apiKey && !items.some(x => x.provider === provider && x.configured))} onClick={() => void previewModels()}>{busy ? "Loading…" : "Load available models"}</button>
          <label className="control-group">Primary model
            {catalog.length ? <select value={model} onChange={e => setModel(e.target.value)}>
              {catalog.map(item => <option key={item.id} value={item.id}>{item.name}{item.free === true ? " · free" : item.free === false ? " · paid" : ""}</option>)}
            </select> : <input value={model} onChange={e => setModel(e.target.value)} placeholder="provider/model-id" />}
          </label>
          <label className="control-group">Routing priority
            <select value={priority} onChange={e => setPriority(Number(e.target.value))}>
              <option value={0}>Primary (0)</option>
              <option value={50}>Secondary (50)</option>
              <option value={100}>Fallback (100)</option>
              <option value={200}>Last resort (200)</option>
            </select>
          </label>
          <button className="search-button" type="button" disabled={busy || !model || ((provider === "ollama" || provider === "freellmapi") && !baseUrl) || (Boolean(registry.find(item => item.id === provider)?.requires_api_key) && !apiKey && !items.some(x => x.provider === provider && x.configured))} onClick={() => void saveAndValidate()}>{busy ? "Working…" : "Save & test connection"}</button>
        </div>
        {catalogLoading ? <p role="status" className="hint">Loading available models…</p> : null}
        <p className="hint">Provider options and model catalogs are loaded from the server registry. Free/paid labels appear only when the provider supplies pricing metadata. Enabled providers are used in the server fallback order.</p>
        {message ? <p role="status" className="hint">{message}</p> : null}
      </div>
      <div className="search-panel" aria-label="Live AI provider diagnostics">
        <div className="section-heading">
          <div>
            <p className="eyebrow">CONNECTION DIAGNOSTICS</p>
            <h3>Live provider health · {diagnostics?.status ?? "checking"}</h3>
            <p className="hint">{diagnostics?.detail ?? "Checking enabled provider credentials, endpoint connectivity and selected model availability…"}</p>
            {diagnostics?.code ? <code>{diagnostics.code}</code> : null}
          </div>
          <button className="auth-button" type="button" disabled={busy} onClick={() => void load()}>
            Refresh diagnostics
          </button>
        </div>
        {diagnostics?.items.map(item => (
          <div className="result-title" key={item.provider} style={{ marginTop: "0.65rem" }}>
            <div>
              <strong>{item.label} · {item.status}</strong>
              <p><code>{item.code}</code> · {item.model}</p>
              <p className="hint">{item.detail}</p>
            </div>
          </div>
        ))}
      </div>
      <div className="results-list">
        {items.map(item => <article className="result-card" key={item.provider}>
          <div className="result-title"><div><strong>{item.provider}</strong><p>{item.selected_model} · {item.enabled ? "Enabled" : "Disabled"} · Priority {item.priority} · {item.last_validation_status}</p></div>
            <button className="remove-button" type="button" disabled={busy} onClick={() => void setProviderEnabled(item, !item.enabled)}>{item.enabled ? "Disable" : "Enable"}</button>
            <button className="remove-button" type="button" disabled={busy} onClick={() => void remove(item.provider)}>Disconnect</button></div>
          {item.key_hint ? <p>Key ending in ••••{item.key_hint}</p> : null}
          {item.base_url ? <p>{item.base_url}</p> : null}
        </article>)}
      </div>
      </section>
      <details ref={agentSettingsRef} className="search-panel agent-advanced-settings">
        <summary>Configure Coding agent · required for contribution workflows</summary>
        <p className="hint">
          A connected provider does not by itself complete agent setup. Configure the Coding
          profile below, enable it, select the validated provider and model, grant repository.read
          and sandbox.write, save the profile, and run the test before starting contributions.
        </p>
        <AgentProfilesPanel apiBaseUrl={apiBaseUrl} />
      </details>
    </>
  );
}
