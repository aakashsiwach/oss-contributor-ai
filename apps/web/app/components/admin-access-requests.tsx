"use client";

import { useCallback, useEffect, useState } from "react";

type AccessRequest = { id: string; github_login: string; avatar_url: string | null; created_at: string };

const headers = { "X-Requested-With": "oss-contributor-ai", "Content-Type": "application/json" };

export default function AdminAccessRequests() {
  const [items, setItems] = useState<AccessRequest[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const response = await fetch("/api/v1/admin/access/requests", { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail ?? "Could not load access requests.");
      const data = await response.json() as { items: AccessRequest[] };
      setItems(data.items);
      setError(null);
    } catch (err) { setError(err instanceof Error ? err.message : "Could not load access requests."); }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const decide = async (id: string, action: "approve" | "reject") => {
    setBusy(id);
    try {
      const response = await fetch(`/api/v1/admin/access/requests/${id}`, {
        method: "POST", credentials: "include", headers,
        body: JSON.stringify({ action }),
      });
      if (!response.ok) throw new Error((await response.json().catch(() => null))?.detail ?? "Could not update access.");
      await load();
    } catch (err) { setError(err instanceof Error ? err.message : "Could not update access."); }
    finally { setBusy(null); }
  };

  return (
    <section className="admin-access-panel">
      <div className="admin-access-heading"><div><p className="eyebrow">OWNER CONTROLS</p><h2>Access requests</h2><p>New GitHub accounts stay locked until you approve them.</p></div><button className="auth-button" type="button" onClick={() => void load()}>Refresh</button></div>
      {error ? <p role="alert" className="connector-error">{error}</p> : null}
      {!items.length ? <p className="hint">No pending access requests.</p> : (
        <ul className="admin-access-list">
          {items.map((item) => <li key={item.id}>
            <div><strong>@{item.github_login}</strong><span className="hint">Requested {new Date(item.created_at).toLocaleDateString()}</span></div>
            <div className="admin-access-actions">
              <button className="auth-button" type="button" disabled={busy === item.id} onClick={() => void decide(item.id, "approve")}>Approve</button>
              <button className="auth-button" type="button" disabled={busy === item.id} onClick={() => void decide(item.id, "reject")}>Reject</button>
            </div>
          </li>)}
        </ul>
      )}
    </section>
  );
}
