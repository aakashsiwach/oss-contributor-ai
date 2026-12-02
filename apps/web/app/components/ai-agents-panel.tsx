"use client";

import { useCallback, useEffect, useState } from "react";

type Provider = "openrouter" | "ollama";
type ProviderStatus = {
  provider: Provider;
  configured: boolean;
  enabled: boolean;
  selected_model: string;
  key_hint?: string | null;
  last_validation_status: string;
  last_validated_at?: string | null;
  base_url?: string | null;
};

const csrf = { "X-Requested-With": "oss-contributor-ai" };

export default function AIAgentsPanel() {
  const [items, setItems] = useState<ProviderStatus[]>([]);
  const [provider, setProvider] = useState<Provider>("openrouter");
  const [apiKey, setApiKey] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("openai/gpt-4o-mini");
  const [fallback, setFallback] = useState("qwen2.5-coder");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const load = useCallback(async () => {
    const response = await fetch("/api/v1/ai/providers", { credentials: "include" });
    if (!response.ok) throw new Error("Could not load your provider connections.");
    const data = await response.json() as { items: ProviderStatus[] };
    setItems(data.items);
  }, []);

  useEffect(() => { void load().catch((error: Error) => setMessage(error.message)); }, [load]);

  async function saveAndValidate() {
    setBusy(true); setMessage("");
    try {
      const body = {
        provider,
        api_key: provider === "openrouter" ? apiKey || undefined : undefined,
        base_url: provider === "ollama" ? baseUrl : undefined,
        selected_model: model,
        enabled: true,
      };
      const saved = await fetch(`/api/v1/ai/providers/${provider}`, {
        method: "PUT", credentials: "include", headers: { ...csrf, "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (!saved.ok) throw new Error((await saved.json()).detail || "Could not save provider.");
      const validated = await fetch(`/api/v1/ai/providers/${provider}/validate`, {
        method: "POST", credentials: "include", headers: csrf,
      });
      if (!validated.ok) throw new Error((await validated.json()).detail || "Provider validation failed.");
      setApiKey("");
      await load();
      setMessage("Provider connected and validated.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Provider setup failed.");
    } finally { setBusy(false); }
  }

  async function remove(target: Provider) {
    setBusy(true);
    try {
      const response = await fetch(`/api/v1/ai/providers/${target}`, { method: "DELETE", credentials: "include", headers: csrf });
      if (!response.ok) throw new Error("Could not remove provider.");
      await load(); setMessage(`${target} connection removed.`);
    } catch (error) { setMessage(error instanceof Error ? error.message : "Remove failed."); }
    finally { setBusy(false); }
  }

  return (
    <section id="ai-agents" className="discovery" aria-labelledby="ai-agents-title">
      <div className="section-heading">
        <div><p className="eyebrow">PERSONAL MODEL WORKSPACE</p><h2 id="ai-agents-title">AI Agents & Models</h2>
          <p>Connect your own inference providers. Credentials are stored per account and never displayed again.</p></div>
      </div>
      <div className="search-panel">
        <div className="tabs" role="tablist" aria-label="AI provider">
          <button type="button" className={provider === "openrouter" ? "tab active" : "tab"} onClick={() => setProvider("openrouter")}>OpenRouter</button>
          <button type="button" className={provider === "ollama" ? "tab active" : "tab"} onClick={() => setProvider("ollama")}>Ollama</button>
        </div>
        <div className="search-controls">
          {provider === "openrouter" ? <label className="control-group">API key <input type="password" autoComplete="new-password" value={apiKey} onChange={e => setApiKey(e.target.value)} placeholder="sk-or-…" /></label> :
            <label className="control-group">Ollama HTTPS URL <input value={baseUrl} onChange={e => setBaseUrl(e.target.value)} placeholder="https://ollama.example.com" /></label>}
          <label className="control-group">Primary model <input value={model} onChange={e => setModel(e.target.value)} placeholder="provider/model-id" /></label>
          <label className="control-group">Fallback preference <input value={fallback} onChange={e => setFallback(e.target.value)} /></label>
          <button className="search-button" type="button" disabled={busy || (provider === "openrouter" && !apiKey && !items.some(x => x.provider === provider && x.configured))} onClick={() => void saveAndValidate()}>{busy ? "Working…" : "Save & test connection"}</button>
        </div>
        <p className="hint">Fallback is a preference preview in this UI; it is not active until server-side routing is configured. Model availability and pricing are provider-controlled.</p>
        {message ? <p role="status" className="hint">{message}</p> : null}
      </div>
      <div className="results-list">
        {items.map(item => <article className="result-card" key={item.provider}>
          <div className="result-title"><div><strong>{item.provider}</strong><p>{item.selected_model} · {item.enabled ? "Enabled" : "Disabled"} · {item.last_validation_status}</p></div>
            <button className="remove-button" type="button" disabled={busy} onClick={() => void remove(item.provider)}>Disconnect</button></div>
          {item.key_hint ? <p>Key ending in ••••{item.key_hint}</p> : null}
          {item.base_url ? <p>{item.base_url}</p> : null}
        </article>)}
      </div>
    </section>
  );
}
