"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import DiscoveryDashboard from "../discovery-dashboard";
import { createApiClient } from "../lib/api-client";
import {
  DEFAULT_GITHUB_AUTH_STATE,
  formatAuthError,
  type GitHubAuthIntegration,
  type GitHubAuthState,
} from "../lib/auth";
import GitHubConnectionStatus from "./github-connection-status";
import ConnectedGitHubRepositories from "./connected-github-repositories";
import AdminAccessRequests from "./admin-access-requests";
import AIAgentsPanel from "./ai-agents-panel";

const workspaceTabs = [
  { href: "#overview", label: "Overview" },
  { href: "#repositories", label: "Repositories" },
  { href: "#discover", label: "Discover" },
  { href: "#saved", label: "Saved" },
  { href: "#contexts", label: "Contexts" },
  { href: "#tasks", label: "Tasks & PRs" },
  { href: "#ai-agents", label: "AI Agents" },
  { href: "#operations", label: "Operations & Settings" },
];

export default function WorkspaceShell() {
  const apiClient = useMemo(() => createApiClient(), []);
  const [authState, setAuthState] = useState<GitHubAuthState>({
    status: "loading",
    user: null,
    note: "Checking session…",
  });
  const [authEpoch, setAuthEpoch] = useState(0);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [authErrorMessage, setAuthErrorMessage] = useState<string | null>(null);
  const loginUrl = apiClient.getGitHubLoginUrl();

  const refreshSession = useCallback(async (signal?: AbortSignal) => {
    try {
      const config = await apiClient.getAuthConfig(signal);
      if (signal?.aborted) return;
      if (!config.enabled) {
        setAuthState({
          ...DEFAULT_GITHUB_AUTH_STATE,
          status: "disabled",
          required: true,
          note: "GitHub sign-in is not configured on this server yet.",
        });
        return;
      }
      const user = await apiClient.getCurrentUser(signal);
      if (signal?.aborted) return;
      if (user) {
        setAuthState({
          status:
            user.access_status === "pending"
              ? "pending_approval"
              : user.access_status === "rejected"
                ? "rejected"
                : "connected",
          user: {
            id: user.id,
            login: user.github_login,
            avatarUrl: user.avatar_url ?? undefined,
            isAdmin: user.is_admin,
          },
          required: true,
          note:
            user.access_status === "pending"
              ? "Your GitHub account is connected. Workspace access is waiting for owner approval."
              : user.access_status === "rejected"
                ? "Workspace access was not approved. Contact the platform owner."
                : `Signed in as @${user.github_login}.`,
        });
      } else {
        setAuthState({
          status: "disconnected",
          user: null,
          required: true,
          note: "Sign in with your own GitHub account to open your private workspace.",
        });
      }
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return;
      setAuthState({
        ...DEFAULT_GITHUB_AUTH_STATE,
        status: "disabled",
        required: true,
        note: "Could not verify your session. Check the API connection and retry.",
      });
    }
  }, [apiClient]);

  useEffect(() => {
    const url = new URL(window.location.href);
    const code = url.searchParams.get("auth_error");
    const formatted = formatAuthError(code);
    if (formatted) {
      setAuthErrorMessage(formatted);
      url.searchParams.delete("auth_error");
      window.history.replaceState(null, "", url.pathname + url.search + url.hash);
    }
    const controller = new AbortController();
    void refreshSession(controller.signal);
    return () => controller.abort();
  }, [refreshSession]);

  const handleLogout = useCallback(async () => {
    if (isLoggingOut) return;
    setIsLoggingOut(true);
    try {
      await apiClient.logout();
      window.location.assign("/");
    } catch (err) {
      setAuthErrorMessage(
        err instanceof Error ? err.message : "Could not sign out cleanly. Please try again.",
      );
      setIsLoggingOut(false);
    }
  }, [apiClient, isLoggingOut]);

  const handleUnauthorized = useCallback(() => {
    setAuthState({
      status: "disconnected",
      user: null,
      required: true,
      note: "Your session expired. Sign in again to continue.",
    });
  }, []);

  const authIntegration: GitHubAuthIntegration = {
    state: authState,
    loginUrl,
    isBusy: isLoggingOut,
    onDisconnect: () => void handleLogout(),
  };

  const canEnterWorkspace = authState.status === "connected";

  return (
    <>
      <header className="topbar dashboard-topbar">
        <Link className="brand" href="/">OSS Contributor AI</Link>
        <div className="dashboard-topbar-actions">
          <Link className="marketing-return" href="/">Website</Link>
          <GitHubConnectionStatus integration={authIntegration} />
        </div>
      </header>

      {authState.status === "loading" ? (
        <section className="access-gate" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          <p>Checking your secure GitHub session…</p>
        </section>
      ) : null}

      {authState.status === "disconnected" ? (
        <section className="access-gate">
          <p className="eyebrow">PRIVATE WORKSPACE</p>
          <h1>Connect your GitHub account</h1>
          <p>{authState.note}</p>
          <a className="primary" href={loginUrl}>Continue with GitHub</a>
          {authErrorMessage ? <p className="notice error" role="alert">{authErrorMessage}</p> : null}
          <p className="hint">You will only see repositories and private data that your own GitHub account can access.</p>
        </section>
      ) : null}

      {authState.status === "disabled" ? (
        <section className="access-gate">
          <p className="eyebrow">SETUP REQUIRED</p>
          <h1>GitHub sign-in is unavailable</h1>
          <p>{authState.note}</p>
          <a className="secondary" href="https://github.com/aakashsiwach/oss-contributor-ai/blob/main/docs/production-readiness.md" target="_blank" rel="noreferrer">View setup requirements</a>
          <button className="auth-button" type="button" onClick={() => void refreshSession()}>Retry connection</button>
        </section>
      ) : null}

      {authState.status === "pending_approval" || authState.status === "rejected" ? (
        <section className="access-gate">
          <p className="eyebrow">ACCOUNT ACCESS</p>
          <h1>{authState.status === "pending_approval" ? "Approval pending" : "Access not approved"}</h1>
          <p>{authState.note}</p>
          <p>Your GitHub identity is verified, but the workspace is locked until access is approved.</p>
        </section>
      ) : null}

      {canEnterWorkspace ? (
        <>
          <section id="overview" className="dashboard-welcome">
            <div>
              <p className="eyebrow">YOUR OPEN-SOURCE WORKSPACE</p>
              <h1>Welcome back, @{authState.user?.login}</h1>
              <p>Discover opportunities, inspect repositories, plan changes, and track your contributions.</p>
            </div>
            <span className="dashboard-secure-label">🔒 Personal GitHub access</span>
          </section>

          <nav className="workspace-nav" aria-label="Workspace categories">
            {workspaceTabs.map((tab) => (
              <a href={tab.href} key={tab.href}>{tab.label}</a>
            ))}
          </nav>

          {authErrorMessage ? (
            <div className="auth-banner" role="alert">
              <span>{authErrorMessage}</span>
              <button type="button" className="auth-button" onClick={() => setAuthErrorMessage(null)}>Dismiss</button>
            </div>
          ) : null}

          <div id="repositories" className="dashboard-anchor">
            <ConnectedGitHubRepositories />
          </div>
          {authState.user?.isAdmin ? <AdminAccessRequests /> : null}
          <DiscoveryDashboard
            apiClientOverride={apiClient}
            authState={authState}
            loginUrl={loginUrl}
            authEpoch={authEpoch}
            authErrorMessage={null}
            onDismissAuthError={() => setAuthErrorMessage(null)}
            onUnauthorized={handleUnauthorized}
          />
          <AIAgentsPanel apiBaseUrl={apiClient.baseUrl} />
        </>
      ) : null}
    </>
  );
}
