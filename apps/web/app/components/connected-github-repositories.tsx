"use client";

import { useCallback, useEffect, useState } from "react";

type GitHubRepo = {
  id: number;
  full_name: string;
  description: string | null;
  html_url: string;
  private: boolean;
  default_branch: string;
  language: string | null;
  stargazers_count: number;
  permissions: { pull?: boolean; push?: boolean; admin?: boolean };
};

// Keep authenticated browser requests on the frontend origin when the API proxy
// is enabled. The session cookie is host-only and must not be sent to Render.
const API_BASE =
  process.env.NEXT_PUBLIC_USE_API_PROXY === "true"
    ? ""
    : (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(/\/$/, "");

export type RepositoryAccessReason = "app_not_installed" | "no_repositories_granted";

type RepositoryListResponse = {
  items: GitHubRepo[];
  reason?: RepositoryAccessReason | null;
  install_url?: string | null;
};

/** Only follow GitHub-hosted links returned by the API. */
function safeGitHubUrl(url: string | null | undefined): string | null {
  return url && url.startsWith("https://github.com/") ? url : null;
}

export function RepositoryAccessNotice({
  reason,
  installUrl,
}: {
  reason: RepositoryAccessReason;
  installUrl?: string | null;
}) {
  const href = safeGitHubUrl(installUrl);
  const notInstalled = reason === "app_not_installed";
  return (
    <div className="connector-notice" role="status">
      <div>
        <strong>
          {notInstalled
            ? "Install the GitHub app on your repositories"
            : "Grant the GitHub app access to repositories"}
        </strong>
        <p className="hint">
          {notInstalled
            ? "You're signed in, but the OSS Contributor AI GitHub app isn't installed on your account or organizations yet. GitHub only shares repositories where the app is installed."
            : "The GitHub app is installed, but no repositories are selected. Choose “All repositories” or add the ones you want to use, then refresh."}
        </p>
      </div>
      {href ? (
        <a className="auth-button" href={href} target="_blank" rel="noreferrer">
          {notInstalled ? "Install the GitHub app" : "Choose repositories"}
        </a>
      ) : (
        <span className="hint">Ask the workspace owner for the GitHub app install link.</span>
      )}
    </div>
  );
}

async function api<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE}/api/v1/github/connected${path}`, {
    credentials: "include",
    cache: "no-store",
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.detail ?? `GitHub request failed (${response.status})`);
  }
  return response.json() as Promise<T>;
}

export default function ConnectedGitHubRepositories() {
  const [repos, setRepos] = useState<GitHubRepo[]>([]);
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [access, setAccess] = useState<{
    reason: RepositoryAccessReason;
    installUrl: string | null;
  } | null>(null);
  const [filter, setFilter] = useState("");
  const [selected, setSelected] = useState<GitHubRepo | null>(null);
  const [files, setFiles] = useState<Array<{ name: string; path: string; type: string; html_url?: string }>>([]);
  const [fileLoading, setFileLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [account, result] = await Promise.all([
        api<{ connected: boolean }>("/account"),
        api<RepositoryListResponse>("/repositories?per_page=100&visibility=all"),
      ]);
      setConnected(account.connected);
      setRepos(result.items);
      setAccess(
        result.reason ? { reason: result.reason, installUrl: result.install_url ?? null } : null,
      );
    } catch (err) {
      setConnected(false);
      setError(err instanceof Error ? err.message : "Could not load GitHub repositories.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const openRepo = async (repo: GitHubRepo) => {
    setSelected(repo);
    setFileLoading(true);
    setFiles([]);
    try {
      const [owner, name] = repo.full_name.split("/");
      const result = await api<Array<{ name: string; path: string; type: string; html_url?: string }>>(
        `/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(name)}/contents`,
      );
      setFiles(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not read repository files.");
    } finally {
      setFileLoading(false);
    }
  };

  const visible = repos.filter((repo) =>
    `${repo.full_name} ${repo.description ?? ""} ${repo.language ?? ""}`
      .toLowerCase()
      .includes(filter.toLowerCase()),
  );

  return (
    <section className="connected-github" aria-label="Connected GitHub repositories">
      <div className="connected-heading">
        <div>
          <p className="eyebrow">CONNECTED APP</p>
          <h2>GitHub repositories</h2>
          <p>
            Browse repositories available to your GitHub account, including private repositories
            permitted by GitHub.
          </p>
        </div>
        <button className="auth-button" type="button" onClick={() => void load()} disabled={loading}>
          Refresh
        </button>
      </div>
      {loading ? <p className="hint">Loading your GitHub connection…</p> : null}
      {error ? (
        <div className="connector-error" role="status">
          <span>{error}</span>
          {!connected ? (
            <a className="auth-button" href={`${API_BASE}/api/v1/auth/github/login`}>
              Connect GitHub
            </a>
          ) : null}
          <button className="auth-button" type="button" onClick={() => void load()}>
            Retry
          </button>
        </div>
      ) : null}
      {!loading && connected && access ? (
        <RepositoryAccessNotice reason={access.reason} installUrl={access.installUrl} />
      ) : null}
      {!loading && connected && !access ? (
        <>
          <div className="connected-toolbar">
            <input
              aria-label="Filter repositories"
              placeholder="Filter repositories…"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
            />
            <span className="hint">
              {visible.length} of {repos.length} repositories
            </span>
          </div>
          <div className="connected-layout">
            <div className="connected-repo-list">
              {visible.map((repo) => (
                <button
                  key={repo.id}
                  type="button"
                  className={`connected-repo ${selected?.id === repo.id ? "selected" : ""}`}
                  onClick={() => void openRepo(repo)}
                >
                  <span className="connected-repo-title">{repo.full_name}</span>
                  <span className="connected-repo-meta">
                    {repo.private ? "Private" : "Public"} · {repo.language ?? "Unknown"} · ★{" "}
                    {repo.stargazers_count}
                  </span>
                  {repo.description ? (
                    <span className="connected-repo-description">{repo.description}</span>
                  ) : null}
                </button>
              ))}
              {!visible.length ? (
                <p className="hint">
                  {repos.length === 0
                    ? "GitHub did not share any repositories with this connection. Check which repositories the GitHub app can access, then refresh."
                    : "No repositories match this filter."}
                </p>
              ) : null}
            </div>
            <div className="connected-file-panel">
              {selected ? (
                <>
                  <div className="connected-file-heading">
                    <strong>{selected.full_name}</strong>
                    <a href={selected.html_url} target="_blank" rel="noreferrer">
                      Open on GitHub ↗
                    </a>
                  </div>
                  <p className="hint">
                    Default branch: {selected.default_branch} ·{" "}
                    {selected.permissions?.push ? "Can push" : "Read access"}
                  </p>
                  {fileLoading ? (
                    <p className="hint">Loading repository files…</p>
                  ) : (
                    <ul className="connected-files">
                      {files.map((file) => (
                        <li key={file.path}>
                          <span>{file.type === "dir" ? "📁" : "📄"}</span>
                          <span>{file.name}</span>
                        </li>
                      ))}
                      {!files.length ? (
                        <li className="hint">No files returned for this directory.</li>
                      ) : null}
                    </ul>
                  )}
                </>
              ) : (
                <p className="hint">Select a repository to inspect its root directory.</p>
              )}
            </div>
          </div>
        </>
      ) : null}
    </section>
  );
}
