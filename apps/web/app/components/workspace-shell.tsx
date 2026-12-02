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

  const refreshSession = useCallback(
    async (signal?: AbortSignal) => {
      try {
        const config = await apiClient.getAuthConfig(signal);
        if (signal?.aborted) {
          return;
        }
        if (!config.enabled && !config.required) {
          setAuthState({
            ...DEFAULT_GITHUB_AUTH_STATE,
            status: "disabled",
            required: false,
          });
          return;
        }
        const user = await apiClient.getCurrentUser(signal);
        if (signal?.aborted) {
          return;
        }
        if (user) {
          setAuthState({
            status: user.access_status === "pending" ? "pending_approval" : user.access_status === "rejected" ? "rejected" : "connected",
            user: {
              id: user.id,
              login: user.github_login,
              avatarUrl: user.avatar_url ?? undefined,
            isAdmin: user.is_admin,
            },
            required: config.required,
            note: user.access_status === "pending" ? "Your GitHub account is connected. Portal access is waiting for owner approval." : user.access_status === "rejected" ? "Portal access was not approved. Contact the portal owner." : `Signed in as @${user.github_login}.`,
          });
        } else if (config.enabled) {
          setAuthState({
            status: "disconnected",
            user: null,
            required: config.required,
            note: config.required
              ? "Sign in with GitHub to save opportunities and inspect repositories."
              : "Sign in with GitHub to scope saved opportunities to your account.",
          });
        } else {
          setAuthState({
            ...DEFAULT_GITHUB_AUTH_STATE,
            status: "disabled",
            required: config.required,
          });
        }
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") {
          return;
        }
        setAuthState({
          ...DEFAULT_GITHUB_AUTH_STATE,
          status: "disabled",
          note: "Public discovery works without signing in.",
        });
      }
    },
    [apiClient],
  );

  useEffect(() => {
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      const code = url.searchParams.get("auth_error");
      const formatted = formatAuthError(code);
      if (formatted) {
        setAuthErrorMessage(formatted);
        url.searchParams.delete("auth_error");
        window.history.replaceState(null, "", url.pathname + url.search + url.hash);
      }
    }

    const controller = new AbortController();
    void refreshSession(controller.signal);
    return () => controller.abort();
  }, [refreshSession]);

  const handleLogout = useCallback(async () => {
    if (isLoggingOut) {
      return;
    }
    setIsLoggingOut(true);
    try {
      await apiClient.logout();
      setAuthState((prev) => ({
        status: "disconnected",
        user: null,
        required: prev.required,
        note: "Signed out.",
      }));
      setAuthEpoch((prev) => prev + 1);
    } catch (err) {
      setAuthErrorMessage(
        err instanceof Error ? err.message : "Could not sign out cleanly. Please try again.",
      );
    } finally {
      setIsLoggingOut(false);
    }
  }, [apiClient, isLoggingOut]);

  const handleUnauthorized = useCallback(() => {
    setAuthState((prev) => ({
      status: prev.status === "disabled" ? "disabled" : "disconnected",
      user: null,
      required: true,
      note: "Your session expired or sign-in is required.",
    }));
  }, []);

  const authIntegration: GitHubAuthIntegration = {
    state: authState,
    loginUrl,
    isBusy: isLoggingOut,
    onDisconnect: () => {
      void handleLogout();
    },
  };

  return (
    <>
      <header className="topbar">
        <Link className="brand" href="/">
          OSS Contributor AI
        </Link>
        <GitHubConnectionStatus integration={authIntegration} />
      </header>

      {authState.status === "pending_approval" || authState.status === "rejected" ? (
        <section className="access-gate">
          <h1>{authState.status === "pending_approval" ? "Approval pending" : "Access not approved"}</h1>
          <p>{authState.note}</p>
          <p>Your GitHub account is authenticated, but the portal remains locked until the owner approves access.</p>
        </section>
      ) : null}

      {authState.status === "disconnected" && authState.required ? (
        <section className="access-gate">
          <h1>Private workspace</h1>
          <p>Sign in with your GitHub account to request access.</p>
          <a className="primary" href={loginUrl}>Continue with GitHub</a>
        </section>
      ) : null}

      {authState.status === "loading" ? (
        <section className="access-gate"><p>Checking your secure session…</p></section>
      ) : null}

      {authState.status !== "loading" &&
      authState.status !== "pending_approval" &&
      authState.status !== "rejected" &&
      !(authState.status === "disconnected" && authState.required) ? (
        <>
          <section className="hero">
            <p className="eyebrow">OPEN-SOURCE CONTRIBUTION WORKSPACE</p>
            <h1>
              Find meaningful work.
              <br />
              <span>Make it better.</span>
            </h1>
            <p className="intro">
              Discover public GitHub projects and contribution opportunities. Review
              the context first; meaningful, maintainer-friendly contributions come
              before automation.
            </p>
            <div className="actions">
              <a
                className="primary"
                href="https://github.com/aakashsiwach/oss-contributor-ai"
                target="_blank"
                rel="noopener noreferrer"
              >
                View project on GitHub
              </a>
              <a
                className="secondary"
                href="https://github.com/aakashsiwach/oss-contributor-ai/blob/main/docs/roadmap.md"
                target="_blank"
                rel="noopener noreferrer"
              >
                View implementation roadmap
              </a>
            </div>
          </section>
          {authState.status === "connected" ? <ConnectedGitHubRepositories /> : null}
          {authState.user?.isAdmin ? <AdminAccessRequests /> : null}
          <DiscoveryDashboard
            apiClientOverride={apiClient}
            authState={authState}
            loginUrl={loginUrl}
            authEpoch={authEpoch}
            authErrorMessage={authErrorMessage}
            onDismissAuthError={() => setAuthErrorMessage(null)}
            onUnauthorized={handleUnauthorized}
          />
        </>
      ) : null}
    </>
  );
}
