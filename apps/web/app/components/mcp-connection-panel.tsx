"use client";

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";

type MCPToken = {
  id: string;
  name: string;
  scopes: string[];
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};
type MCPTokenResponse = MCPToken & { token: string };

const SCOPE_OPTIONS = [
  { value: "tasks:read", label: "Read task and pipeline status" },
  { value: "tasks:write", label: "Create contribution tasks from open GitHub issues after repository inspection" },
  { value: "repository:read", label: "Read pinned repository context and scoped source files" },
  { value: "ci:read", label: "Read synchronized CI runs and redacted job logs" },
  { value: "workflow:run", label: "Start an explicitly requested contribution pipeline" },
  { value: "workflow:control", label: "Retry, pause, resume, and cancel pipelines" },
  { value: "tasks:approve", label: "Approve the exact validated patch digest" },
  { value: "github:write", label: "Create draft pull requests after approval (also requires GitHub public_repo/repo permission)" },
  { value: "executor:write", label: "Claim and submit a scoped external coding-executor patch after an OSS failure" },
];

function csrfHeaders(): Record<string, string> {
  return { "X-Requested-With": "oss-contributor-ai" };
}

export function MCPConnectionPanel({ apiBaseUrl }: { apiBaseUrl: string }) {
  const [tokens, setTokens] = useState<MCPToken[]>([]);
  const [name, setName] = useState("My OSSAI MCP client");
  const [scopes, setScopes] = useState<string[]>(["tasks:read", "repository:read", "ci:read"]);
  const [expiresInDays, setExpiresInDays] = useState(30);
  const [issuedToken, setIssuedToken] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  const endpoint = useMemo(() => {
    if (typeof window === "undefined") return "/mcp/";
    return new URL("/mcp/", window.location.origin).toString();
  }, []);

  const load = useCallback(async () => {
    const response = await fetch(apiBaseUrl + "/api/v1/mcp/tokens", { credentials: "include" });
    if (!response.ok) throw new Error("Could not load MCP access tokens. Sign in again and retry.");
    const payload = await response.json() as { items: MCPToken[] };
    setTokens(payload.items);
  }, [apiBaseUrl]);

  useEffect(() => { void load().catch((error: Error) => setMessage(error.message)); }, [load]);

  function toggleScope(scope: string, checked: boolean) {
    setScopes(current => checked ? [...current, scope] : current.filter(item => item !== scope));
  }

  async function createToken(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || scopes.length === 0) return;
    setBusy(true);
    setMessage("");
    setIssuedToken(null);
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/mcp/tokens", {
        method: "POST",
        credentials: "include",
        headers: { ...csrfHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({ name, scopes, expires_in_days: expiresInDays }),
      });
      const payload = await response.json() as MCPTokenResponse | { detail?: string };
      if (!response.ok || !("token" in payload)) {
        throw new Error("detail" in payload ? payload.detail || "Could not create MCP token." : "Could not create MCP token.");
      }
      setIssuedToken(payload.token);
      setMessage("Token created. Copy it now; the raw token will not be shown again.");
      await load();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not create MCP token.");
    } finally {
      setBusy(false);
    }
  }

  async function revokeToken(tokenId: string) {
    setBusy(true);
    setMessage("");
    try {
      const response = await fetch(apiBaseUrl + "/api/v1/mcp/tokens/" + tokenId, {
        method: "DELETE",
        credentials: "include",
        headers: csrfHeaders(),
      });
      if (!response.ok) throw new Error("Could not revoke MCP token.");
      setIssuedToken(null);
      await load();
      setMessage("Token revoked. Connected MCP clients using it will lose access.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not revoke MCP token.");
    } finally {
      setBusy(false);
    }
  }

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setMessage("Copied to clipboard.");
    } catch {
      setMessage("Clipboard access is unavailable. Select and copy the value manually.");
    }
  }

  const clientConfig = issuedToken
    ? JSON.stringify({
        mcpServers: {
          "oss-contributor-ai": {
            url: endpoint,
            headers: { Authorization: "Bearer " + issuedToken },
          },
        },
      }, null, 2)
    : "";

  return (
    <section className="search-panel" aria-label="MCP connection">
      <div className="section-heading">
        <div>
          <p className="eyebrow">MODEL CONTEXT PROTOCOL</p>
          <h3>Connect an MCP client</h3>
          <p className="hint">
            Connect Claude Desktop, Cursor, or another MCP host to inspect tasks for this account,
            repository context, CI logs, and (when granted) control the existing workflow.
          </p>
        </div>
      </div>
      <form className="search-controls" onSubmit={event => void createToken(event)}>
        <label className="control-group">
          Token name
          <input value={name} maxLength={80} onChange={event => setName(event.target.value)} required />
        </label>
        <label className="control-group">
          Expires in
          <select value={expiresInDays} onChange={event => setExpiresInDays(Number(event.target.value))}>
            <option value={7}>7 days</option>
            <option value={30}>30 days</option>
            <option value={60}>60 days</option>
            <option value={90}>90 days</option>
          </select>
        </label>
        <fieldset className="control-group" style={{ border: 0, padding: 0 }}>
          <legend>Permissions</legend>
          {SCOPE_OPTIONS.map(option => (
            <label key={option.value} style={{ display: "flex", gap: "0.5rem", alignItems: "center", margin: "0.4rem 0" }}>
              <input
                type="checkbox"
                checked={scopes.includes(option.value)}
                onChange={event => toggleScope(option.value, event.target.checked)}
              />
              <span>{option.label}</span>
            </label>
          ))}
        </fieldset>
        <button className="search-button" type="submit" disabled={busy || !name.trim() || scopes.length === 0}>
          {busy ? "Working…" : "Create MCP token"}
        </button>
      </form>
      {issuedToken ? (
        <div className="result-card">
          <strong>One-time token</strong>
          <p className="hint">Treat this like a password. It is shown only in this response and is not stored in plaintext.</p>
          <textarea readOnly rows={2} value={issuedToken} aria-label="New MCP token" />
          <button className="auth-button" type="button" onClick={() => void copy(issuedToken)}>Copy token</button>
          <strong>Client configuration</strong>
          <textarea readOnly rows={7} value={clientConfig} aria-label="MCP client configuration" />
          <button className="auth-button" type="button" onClick={() => void copy(clientConfig)}>Copy client configuration</button>
          <p className="hint">The endpoint is {endpoint}. For remote deployment, MCP_ALLOWED_HOSTS and MCP_ALLOWED_ORIGINS must include the frontend/API host used by this connection.</p>
        </div>
      ) : null}
      {message ? <p className="hint" role="status">{message}</p> : null}
      <div className="results-list">
        {tokens.map(token => (
          <article className="result-card" key={token.id}>
            <div className="result-title">
              <div>
                <strong>{token.name}</strong>
                <p className="hint">{token.scopes.join(" · ")}</p>
                <p className="hint">
                  Expires {new Date(token.expires_at).toLocaleString()}
                  {token.last_used_at ? " · Last used " + new Date(token.last_used_at).toLocaleString() : " · Not used yet"}
                  {token.revoked_at ? " · Revoked" : ""}
                </p>
              </div>
              <button className="remove-button" type="button" disabled={busy || Boolean(token.revoked_at)} onClick={() => void revokeToken(token.id)}>
                Revoke
              </button>
            </div>
          </article>
        ))}
        {tokens.length === 0 ? <p className="hint">No MCP access tokens created yet.</p> : null}
      </div>
    </section>
  );
}
