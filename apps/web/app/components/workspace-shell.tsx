"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import AgentUsagePanel from "./agent-usage-panel";
import SetupChecklist from "./setup-checklist";

const workspaceTabs = [
  { href: "#repositories", label: "Repositories", group: "Workspace" },
  { href: "#discover", label: "Discover", group: "Discover" },
  { href: "#saved", label: "Saved opportunities", group: "Discover" },
  { href: "#contexts", label: "Repository contexts", group: "Analyze" },
  { href: "#tasks", label: "Tasks & PRs", group: "Build" },
  { href: "#ai-agents", label: "Agent Management", group: "Build" },
  { href: "#agent-usage", label: "Agent Usage", group: "Build" },
  { href: "#operations", label: "Operations & Settings", group: "Manage" },
] as const;

const workspaceGroups = [
  { id: "Workspace", label: "Workspace", tabs: ["#repositories"] },
  { id: "Discover", label: "Discover", tabs: ["#discover", "#saved"] },
  { id: "Analyze", label: "Analyze", tabs: ["#contexts"] },
  { id: "Build", label: "Build", tabs: ["#tasks", "#ai-agents", "#agent-usage"] },
  { id: "Manage", label: "Manage", tabs: ["#operations"] },
] as const;

const ACTIVE_TAB_STORAGE_KEY = "oss-contributor-ai:active-tab";
const ACTIVE_GROUP_STORAGE_KEY = "oss-contributor-ai:active-group";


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
  const [setupComplete, setSetupComplete] = useState(false);
  const [setupChecked, setSetupChecked] = useState(false);
  const [activationNotice, setActivationNotice] = useState<string | null>(null);
  const activationRequestedRef = useRef(false);
  const previousSetupCompleteRef = useRef<boolean | null>(null);
  const [activeTab, setActiveTab] = useState<string>("#discover");
  const [activeGroup, setActiveGroup] = useState<string>("Discover");
  const pendingTabScrollRef = useRef<string | null>(null);
  const loginUrl = apiClient.getGitHubLoginUrl();

  const refreshSession = useCallback(async (signal?: AbortSignal) => {
    try {
      // Both endpoints are read-only. Fetch in parallel to avoid serial network latency.
      const [config, user] = await Promise.all([
        apiClient.getAuthConfig(signal),
        apiClient.getCurrentUser(signal),
      ]);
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
            scopes: user.github_write_authorized ? ["public_repo"] : [],
          },
          required: true,
          note:
            user.access_status === "pending"
              ? "Your GitHub account is connected. Workspace access is waiting for owner approval."
              : user.access_status === "rejected"
                ? "Workspace access was not approved. Contact the platform owner."
                : user.github_write_authorized
                ? `Signed in as @${user.github_login}.`
                : `Signed in as @${user.github_login}, but public repository write permission is missing. Reauthorize GitHub to grant it.`,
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
    const storedTab = window.localStorage.getItem(ACTIVE_TAB_STORAGE_KEY);
    const storedGroup = window.localStorage.getItem(ACTIVE_GROUP_STORAGE_KEY);
    // Migrate the previous welcome-screen tab to the real dashboard landing area.
    const restoredTab = storedTab === "#overview" ? "#discover" : storedTab;
    if (restoredTab && workspaceTabs.some((tab) => tab.href === restoredTab)) {
      setActiveTab(restoredTab);
      const group = workspaceTabs.find((tab) => tab.href === restoredTab)?.group;
      if (group) setActiveGroup(group);
      if (restoredTab !== storedTab) {
        window.localStorage.setItem(ACTIVE_TAB_STORAGE_KEY, restoredTab);
        window.localStorage.setItem(ACTIVE_GROUP_STORAGE_KEY, group ?? "Discover");
      }
    }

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

  const canEnterWorkspace = authState.status === "connected";
  const handleSetupStatusChange = useCallback((complete: boolean, checked: boolean) => {
    const wasComplete = previousSetupCompleteRef.current;
    previousSetupCompleteRef.current = complete;
    setSetupComplete(complete);
    setSetupChecked(checked);

    if (!complete) {
      activationRequestedRef.current = false;
      setActivationNotice(null);
    } else if (checked && !activationRequestedRef.current) {
      // Setup verification is repeated on dashboard loads/focus. The API uses a
      // stable per-user idempotency key, so this starts one durable initial scan.
      activationRequestedRef.current = true;
      setActivationNotice("Starting your autonomous discovery scan…");
      void apiClient.activateAutonomousWorkflow().then((job) => {
        setActivationNotice(
          job.status === "queued"
            ? "Autonomous discovery is queued and will start automatically."
            : job.status === "running"
              ? "Autonomous discovery is running."
              : `Initial autonomous discovery status: ${job.status}.`,
        );
      }).catch((error: unknown) => {
        activationRequestedRef.current = false;
        setActivationNotice(
          error instanceof Error
            ? `Automatic startup could not be queued: ${error.message}`
            : "Automatic startup could not be queued. Refresh the dashboard to retry.",
        );
      });
    }

    // Completing setup from the Coding profile must enter the actual workspace.
    // Only redirect on the incomplete -> complete transition; setup is re-checked on
    // every window focus and must not pull users away from Agent Management.
    if (complete && wasComplete === false && activeTab === "#ai-agents") {
      setActiveTab("#discover");
      setActiveGroup("Discover");
      window.localStorage.setItem(ACTIVE_TAB_STORAGE_KEY, "#discover");
      window.localStorage.setItem(ACTIVE_GROUP_STORAGE_KEY, "Discover");
      pendingTabScrollRef.current = "#discover";
    }
  }, [activeTab, apiClient]);

  const activateTab = useCallback((href: string, scrollTarget: string = href) => {
    const tab = workspaceTabs.find((item) => item.href === href);
    if (!tab) return;
    setActiveTab(href);
    setActiveGroup(tab.group);
    window.localStorage.setItem(ACTIVE_TAB_STORAGE_KEY, href);
    window.localStorage.setItem(ACTIVE_GROUP_STORAGE_KEY, tab.group);
    pendingTabScrollRef.current = scrollTarget;
  }, []);

  const activateGroup = useCallback((groupId: string) => {
    setActiveGroup(groupId);
    window.localStorage.setItem(ACTIVE_GROUP_STORAGE_KEY, groupId);
    const group = workspaceGroups.find((item) => item.id === groupId);
    const firstTab = group?.tabs[0];
    if (firstTab) activateTab(firstTab);
  }, [activateTab]);

  useEffect(() => {
    if (!canEnterWorkspace) return;
    const sections = workspaceTabs
      .filter((tab) => tab.href !== "#discover")
      .map((tab) => document.querySelector<HTMLElement>(tab.href))
      .filter((section): section is HTMLElement => Boolean(section));
    if (sections.length === 0) return;
    const observer = new IntersectionObserver((entries) => {
      const visible = entries
        .filter((entry) => entry.isIntersecting)
        .sort((a, b) => b.intersectionRatio - a.intersectionRatio)[0];
      if (!visible) return;
      const href = `#${visible.target.id}`;
      const tab = workspaceTabs.find((item) => item.href === href);
      if (!tab) return;
      setActiveTab(href);
      setActiveGroup(tab.group);
      window.localStorage.setItem(ACTIVE_TAB_STORAGE_KEY, href);
      window.localStorage.setItem(ACTIVE_GROUP_STORAGE_KEY, tab.group);
    }, { rootMargin: "-110px 0px -68% 0px", threshold: [0, 0.15, 0.4, 0.7] });
    sections.forEach((section) => observer.observe(section));
    return () => observer.disconnect();
  }, [activeTab, canEnterWorkspace]);

  const authIntegration: GitHubAuthIntegration = {
    state: authState,
    loginUrl,
    isBusy: isLoggingOut,
    onDisconnect: () => void handleLogout(),
  };

  const hasRestoredWorkspaceRef = useRef(false);

  useEffect(() => {
    const target = pendingTabScrollRef.current;
    if (!target) return;
    pendingTabScrollRef.current = null;
    window.requestAnimationFrame(() => {
      document.querySelector<HTMLElement>(target)?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    });
  }, [activeTab]);

  useEffect(() => {
    if (!canEnterWorkspace || hasRestoredWorkspaceRef.current) return;
    hasRestoredWorkspaceRef.current = true;
    window.requestAnimationFrame(() => {
      document.querySelector<HTMLElement>(activeTab)?.scrollIntoView({
        behavior: "auto",
        block: "start",
      });
    });
  }, [activeTab, canEnterWorkspace]);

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
          {!setupComplete ? (
            <section className="dashboard-welcome dashboard-anchor" aria-label="Workspace introduction">
              <div>
                <p className="eyebrow">YOUR OPEN-SOURCE WORKSPACE</p>
                <h1>Welcome, @{authState.user?.login}</h1>
                <p>Discover opportunities, inspect repositories, plan changes, and track your contributions.</p>
              </div>
              <span className="dashboard-secure-label">🔒 Personal GitHub access</span>
            </section>
          ) : null}

          <div className="setup-checklist-slot" hidden={setupComplete}>
            <SetupChecklist
              apiBaseUrl={apiClient.baseUrl}
              githubConnected={authState.status === "connected"}
              githubWriteAuthorized={authState.user?.scopes?.includes("public_repo") === true || authState.user?.scopes?.includes("repo") === true}
              onReauthorizeGitHub={() => window.location.assign(loginUrl)}
              onConfigureAgent={() => {
                window.dispatchEvent(new Event("oss-contributor-ai:configure-agent"));
                activateTab("#ai-agents", "#ai-agents");
              }}
              onSetupStatusChange={handleSetupStatusChange}
            />
          </div>

          {setupComplete ? (
            <div className="workspace-navigation" aria-label="Main workspace navigation">
              <nav className="workspace-nav" aria-label="Workspace categories">
                {workspaceGroups.map((group) => (
                  <button
                    className={activeGroup === group.id ? "workspace-nav-group active" : "workspace-nav-group"}
                    type="button"
                    key={group.id}
                    aria-pressed={activeGroup === group.id}
                    onClick={() => activateGroup(group.id)}
                  >
                    {group.label}
                  </button>
                ))}
              </nav>
              <nav className="workspace-subnav" aria-label="Workspace sections">
                {workspaceTabs
                  .filter((tab) => tab.group === activeGroup)
                  .map((tab) => (
                    <button
                      type="button"
                      key={tab.href}
                      className={activeTab === tab.href ? "workspace-subtab active" : "workspace-subtab"}
                      aria-current={activeTab === tab.href ? "page" : undefined}
                      onClick={() => activateTab(tab.href)}
                    >
                      {tab.label}
                    </button>
                  ))}
              </nav>
            </div>
          ) : null}

          {activationNotice ? (
            <div className="autonomous-activation-notice" role="status" aria-live="polite">
              <span>{activationNotice}</span>
              <button
                type="button"
                className="dismiss-button"
                aria-label="Dismiss discovery status"
                onClick={() => setActivationNotice(null)}
              >
                Dismiss
              </button>
            </div>
          ) : null}

          {authErrorMessage ? (
            <div className="auth-banner" role="alert">
              <span>{authErrorMessage}</span>
              <button type="button" className="auth-button" onClick={() => setAuthErrorMessage(null)}>Dismiss</button>
            </div>
          ) : null}

          {setupComplete && activeTab === "#repositories" ? (
            <>
              <div id="repositories" className="dashboard-anchor">
                <ConnectedGitHubRepositories />
              </div>
              {authState.user?.isAdmin ? <AdminAccessRequests /> : null}
            </>
          ) : null}
          {setupComplete && setupChecked ? <DiscoveryDashboard
            activeSection={activeTab}
            apiClientOverride={apiClient}
            authState={authState}
            loginUrl={loginUrl}
            authEpoch={authEpoch}
            authErrorMessage={null}
            onDismissAuthError={() => setAuthErrorMessage(null)}
            onUnauthorized={handleUnauthorized}
            onNavigateSection={activateTab}
          /> : null}
          {!setupComplete || activeTab === "#ai-agents" ? <AIAgentsPanel apiBaseUrl={apiClient.baseUrl} /> : null}
          {setupComplete && activeTab === "#agent-usage" ? <AgentUsagePanel apiBaseUrl={apiClient.baseUrl} /> : null}
          <footer className="workspace-credit">
            <span>© {new Date().getFullYear()} Aakash Siwach. MIT License.</span>
            <span>Developed by <a href="https://github.com/aakashsiwach" target="_blank" rel="noreferrer">Aakash Siwach</a></span>
            <span>Powered by open-source technologies and GitHub APIs</span>
            <span className="workspace-credit-links">
              <a href="https://github.com/aakashsiwach" target="_blank" rel="noreferrer">GitHub profile</a>
              <a href="https://www.linkedin.com/search/results/people/?keywords=Aakash%20Siwach" target="_blank" rel="noreferrer">LinkedIn</a>
              <a href="https://github.com/aakashsiwach/oss-contributor-ai" target="_blank" rel="noreferrer">Project repository</a>
            </span>
          </footer>
        </>
      ) : null}
    </>
  );
}
