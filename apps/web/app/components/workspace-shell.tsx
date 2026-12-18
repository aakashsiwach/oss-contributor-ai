"use client";

import { AUTHOR_GITHUB_URL, AUTHOR_LINKEDIN_URL, PROJECT_REPOSITORY_URL } from "../lib/site-links";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import DiscoveryDashboard from "../discovery-dashboard";
import { createApiClient } from "../lib/api-client";
import {
  DEFAULT_GITHUB_AUTH_STATE,
  authRetryDelayMs,
  formatAuthError,
  type GitHubAuthIntegration,
  type GitHubAuthState,
} from "../lib/auth";
import GitHubConnectionStatus from "./github-connection-status";
import ConnectedGitHubRepositories from "./connected-github-repositories";
import AdminAccessRequests from "./admin-access-requests";
import AIAgentsPanel from "./ai-agents-panel";
import AgentUsagePanel from "./agent-usage-panel";
import EngineeringInsights from "./engineering-insights";
import SetupChecklist from "./setup-checklist";
import {
  DEFAULT_WORKSPACE_TAB,
  WORKSPACE_TABS,
  nextTabForKey,
  panelId,
  resolveWorkspaceTab,
  tabId,
  type WorkspaceTabKey,
} from "../lib/workspace-tabs";

const ACTIVE_TAB_STORAGE_KEY = "oss-contributor-ai:active-tab";

export default function WorkspaceShell() {
  const apiClient = useMemo(() => createApiClient(), []);
  const [authState, setAuthState] = useState<GitHubAuthState>({
    status: "loading",
    user: null,
    note: "Checking session…",
  });
  const [authEpoch, setAuthEpoch] = useState(0);
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [sessionRetryAttempt, setSessionRetryAttempt] = useState(0);
  const [nextSessionRetryAt, setNextSessionRetryAt] = useState<number | null>(null);
  const [retryCountdown, setRetryCountdown] = useState(0);
  const [authErrorMessage, setAuthErrorMessage] = useState<string | null>(null);
  const [setupComplete, setSetupComplete] = useState(false);
  const [setupChecked, setSetupChecked] = useState(false);
  const [activationNotice, setActivationNotice] = useState<string | null>(null);
  const activationRequestedRef = useRef(false);
  const [activeTab, setActiveTab] = useState<WorkspaceTabKey>(DEFAULT_WORKSPACE_TAB);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const navigationRef = useRef<HTMLDivElement | null>(null);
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
      setSessionRetryAttempt(0);
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") return;
      // A 503, timeout or network blip is not a setup problem: keep it distinct from
      // "disabled" (config.enabled === false) and retry automatically.
      setAuthState({
        status: "error",
        user: null,
        required: true,
        note:
          err instanceof Error && err.message
            ? err.message
            : "The workspace service did not respond.",
      });
    }
  }, [apiClient]);

  // Automatic retry with backoff while the session check is failing.
  useEffect(() => {
    if (authState.status !== "error") {
      setNextSessionRetryAt(null);
      return;
    }
    const delay = authRetryDelayMs(sessionRetryAttempt);
    setNextSessionRetryAt(Date.now() + delay);
    const timer = window.setTimeout(() => {
      setSessionRetryAttempt((attempt) => attempt + 1);
      void refreshSession();
    }, delay);
    return () => window.clearTimeout(timer);
  }, [authState.status, sessionRetryAttempt, refreshSession]);

  useEffect(() => {
    if (nextSessionRetryAt === null) return;
    const tick = () => setRetryCountdown(Math.max(0, Math.ceil((nextSessionRetryAt - Date.now()) / 1000)));
    tick();
    const interval = window.setInterval(tick, 1000);
    return () => window.clearInterval(interval);
  }, [nextSessionRetryAt]);

  const retrySessionNow = useCallback(() => {
    setAuthState((previous) => ({ ...previous, status: "loading", note: "Checking session…" }));
    void refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    // Deep link (#tasks) wins over the last tab remembered in this browser.
    const initialTab =
      resolveWorkspaceTab(window.location.hash) ??
      resolveWorkspaceTab(window.localStorage.getItem(ACTIVE_TAB_STORAGE_KEY)) ??
      DEFAULT_WORKSPACE_TAB;
    setActiveTab(initialTab);
    window.localStorage.setItem(ACTIVE_TAB_STORAGE_KEY, initialTab);
    if (window.location.hash && window.location.hash !== `#${initialTab}`) {
      // Normalise legacy hashes such as #operations to their current tab name.
      window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}#${initialTab}`);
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
  const handleSetupStatusChange = useCallback((
    complete: boolean,
    checked: boolean,
    autonomousReady = false,
  ) => {
    // GitHub sign-in unlocks the workspace. Agent-driven automation is activated
    // only when the user has explicitly configured a ready agent and write access.
    setSetupComplete(complete);
    setSetupChecked(checked);
    if (!autonomousReady) {
      activationRequestedRef.current = false;
      setActivationNotice(null);
      return;
    }
    if (checked && !activationRequestedRef.current) {
      activationRequestedRef.current = true;
      setActivationNotice("Starting your optional AI-assisted discovery workflow…");
      void apiClient.activateAutonomousWorkflow().then((job) => {
        setActivationNotice(
          job.status === "queued"
            ? "AI-assisted discovery is queued."
            : job.status === "running"
              ? "AI-assisted discovery is running."
              : `AI-assisted discovery status: ${job.status}.`,
        );
      }).catch((error: unknown) => {
        activationRequestedRef.current = false;
        setActivationNotice(
          error instanceof Error
            ? `Optional AI workflow could not be queued: ${error.message}`
            : "Optional AI workflow could not be queued. Check the workflow status and retry.",
        );
      });
    }
  }, [apiClient]);

  /** Switch tabs, keep the URL hash in sync (back button works) and remember the tab. */
  const activateTab = useCallback((target: string, options: { history?: "push" | "replace" | "none" } = {}) => {
    const key = resolveWorkspaceTab(target);
    if (!key) return;
    setActiveTab(key);
    setMobileSidebarOpen(false);
    window.localStorage.setItem(ACTIVE_TAB_STORAGE_KEY, key);
    const mode = options.history ?? "push";
    const nextUrl = `${window.location.pathname}${window.location.search}#${key}`;
    if (mode !== "none" && window.location.hash !== `#${key}`) {
      if (mode === "push") window.history.pushState(null, "", nextUrl);
      else window.history.replaceState(null, "", nextUrl);
    }
    // Tabs replace content in place; if the page is scrolled past the tab bar,
    // bring the top of the new panel back into view.
    const nav = navigationRef.current;
    if (nav) {
      const navTop = nav.getBoundingClientRect().top + window.scrollY;
      if (window.scrollY > navTop) window.scrollTo({ top: navTop, behavior: "auto" });
    }
  }, []);

  // Back/forward buttons and manual hash edits switch tabs without adding history.
  useEffect(() => {
    const onHashChange = () => {
      const key = resolveWorkspaceTab(window.location.hash);
      if (key) activateTab(key, { history: "none" });
    };
    window.addEventListener("hashchange", onHashChange);
    window.addEventListener("popstate", onHashChange);
    return () => {
      window.removeEventListener("hashchange", onHashChange);
      window.removeEventListener("popstate", onHashChange);
    };
  }, [activateTab]);

  const authIntegration: GitHubAuthIntegration = {
    state: authState,
    loginUrl,
    isBusy: isLoggingOut,
    onDisconnect: () => void handleLogout(),
  };

  return (
    <>
      <header className="topbar dashboard-topbar">
        <div className="dashboard-brand-group">
          <button type="button" className="sidebar-toggle mobile-sidebar-toggle" aria-label="Open navigation" aria-expanded={mobileSidebarOpen} onClick={() => setMobileSidebarOpen((open) => !open)}>☰</button>
          <Link className="brand" href="/">OSS Contributor AI</Link>
        </div>
        <div className="dashboard-topbar-actions">{authState.user?.login ? <span className="dashboard-user-identity" aria-label={`Signed in as @${authState.user.login}`}>@{authState.user.login}</span> : null}<Link className="marketing-return" href="/">Website</Link></div>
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
          <h1>GitHub sign-in is not configured</h1>
          <p>{authState.note}</p>
          <a className="secondary" href={`${PROJECT_REPOSITORY_URL}/blob/main/docs/github-connected-app.md`} target="_blank" rel="noreferrer">View setup requirements</a>
          <button className="auth-button" type="button" onClick={retrySessionNow}>Check again</button>
        </section>
      ) : null}

      {authState.status === "error" ? (
        <section className="access-gate" role="alert">
          <p className="eyebrow">CONNECTION PROBLEM</p>
          <h1>We couldn&apos;t reach the workspace service</h1>
          <p>Your GitHub sign-in is fine; the workspace API did not answer. This is usually temporary.</p>
          <button className="primary" type="button" onClick={retrySessionNow}>Retry now</button>
          <p className="hint" aria-live="polite">
            {retryCountdown > 0 ? `Retrying automatically in ${retryCountdown}s.` : "Retrying…"}
          </p>
          <details className="raw-error">
            <summary>Technical details</summary>
            <code>{authState.note}</code>
          </details>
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

          <div className="setup-checklist-slot">
            <SetupChecklist
              githubConnected={authState.status === "connected"}
              githubWriteAuthorized={authState.user?.scopes?.includes("public_repo") === true || authState.user?.scopes?.includes("repo") === true}
              onReauthorizeGitHub={() => window.location.assign(`${loginUrl}?write_access=true`)}
              onConfigureAgent={() => {
                window.dispatchEvent(new Event("oss-contributor-ai:configure-agent"));
                activateTab("agents", { history: "replace" });
                // During setup the agent panel is rendered below the checklist.
                window.requestAnimationFrame(() => {
                  document.getElementById("ai-agents")?.scrollIntoView({ behavior: "smooth", block: "start" });
                });
              }}
              apiBaseUrl={apiClient.baseUrl}
              onSetupStatusChange={handleSetupStatusChange}
            />
          </div>

          {setupComplete ? (
            <div className={"workspace-layout" + (sidebarCollapsed ? " sidebar-collapsed" : "") + (mobileSidebarOpen ? " mobile-sidebar-open" : "")}>
              <button type="button" className="sidebar-backdrop" aria-label="Close navigation" onClick={() => setMobileSidebarOpen(false)} />
              <aside className="workspace-sidebar" aria-label="Workspace navigation">
                <div className="sidebar-heading"><span className="sidebar-caption">{sidebarCollapsed ? "MENU" : "WORKSPACE MENU"}</span><button type="button" className="sidebar-toggle desktop-sidebar-toggle" aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!sidebarCollapsed} onClick={() => setSidebarCollapsed((collapsed) => !collapsed)}>{sidebarCollapsed ? "»" : "«"}</button></div>
                <nav
                  ref={navigationRef}
                  className="sidebar-nav"
                  aria-label="Main sections"
                  onKeyDown={(event) => {
                    if (!(event.target instanceof HTMLButtonElement)) return;
                    const currentTab = resolveWorkspaceTab(event.target.id.replace("workspace-tab-", ""));
                    if (!currentTab) return;
                    const nextTab = nextTabForKey(currentTab, event.key);
                    if (!nextTab) return;
                    event.preventDefault();
                    activateTab(nextTab);
                    navigationRef.current
                      ?.querySelector<HTMLButtonElement>(`#${tabId(nextTab)}`)
                      ?.focus();
                  }}
                >
                  <p className="sidebar-group-label">ACCOUNT</p>
                  {WORKSPACE_TABS.filter((tab) => tab.key === "github").map((tab) => <button key={tab.key} type="button" role="tab" id={tabId(tab.key)} aria-selected={activeTab === tab.key} aria-controls={panelId(tab.key)} className={activeTab === tab.key ? "sidebar-link active" : "sidebar-link"} title={tab.label} onClick={() => activateTab(tab.key)}><span aria-hidden="true">⌘</span><span className="sidebar-link-label">{tab.label}</span></button>)}
                  <p className="sidebar-group-label">CONTRIBUTE</p>
                  {WORKSPACE_TABS.filter((tab) => ["repositories","discover","saved","contexts","tasks","activity","insights"].includes(tab.key)).map((tab) => <button key={tab.key} type="button" role="tab" id={tabId(tab.key)} aria-selected={activeTab === tab.key} aria-controls={panelId(tab.key)} className={activeTab === tab.key ? "sidebar-link active" : "sidebar-link"} title={tab.label} onClick={() => activateTab(tab.key)}><span aria-hidden="true">{({repositories:"▤",discover:"⌕",saved:"☆",contexts:"◫",tasks:"✓",activity:"◷",insights:"▥"} as Record<string,string>)[tab.key]}</span><span className="sidebar-link-label">{tab.label}</span></button>)}
                  <p className="sidebar-group-label">AI WORKSPACE</p>
                  {WORKSPACE_TABS.filter((tab) => ["agents","usage","settings"].includes(tab.key)).map((tab) => <button key={tab.key} type="button" role="tab" id={tabId(tab.key)} aria-selected={activeTab === tab.key} aria-controls={panelId(tab.key)} className={activeTab === tab.key ? "sidebar-link active" : "sidebar-link"} title={tab.label} onClick={() => activateTab(tab.key)}><span aria-hidden="true">{({agents:"✧",usage:"◉",settings:"⚙"} as Record<string,string>)[tab.key]}</span><span className="sidebar-link-label">{tab.label}</span></button>)}
                </nav>
              </aside>
              <div className="workspace-main">
                <div className="workspace-navigation" aria-hidden="true" />
                <div role="tabpanel" id={panelId("github")} aria-labelledby={tabId("github")} hidden={activeTab !== "github"}>
                  {activeTab === "github" ? <section className="github-workspace-panel"><div className="section-heading"><div><p className="eyebrow">ACCOUNT CONNECTION</p><h2>GitHub connection</h2><p>Manage your GitHub identity, permissions, and connected repositories.</p></div></div><GitHubConnectionStatus integration={authIntegration} showSignIn={true} /><ConnectedGitHubRepositories />{authState.user?.isAdmin ? <AdminAccessRequests /> : null}</section> : null}
                </div>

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

          {setupComplete ? <div role="tabpanel" id={panelId("repositories")} aria-labelledby={tabId("repositories")} hidden={activeTab !== "repositories"}>{activeTab === "repositories" ? <ConnectedGitHubRepositories /> : null}</div> : null}
          {setupComplete && setupChecked ? <DiscoveryDashboard
            activeSection={`#${activeTab}`}
            apiClientOverride={apiClient}
            authState={authState}
            loginUrl={loginUrl}
            authEpoch={authEpoch}
            authErrorMessage={null}
            onDismissAuthError={() => setAuthErrorMessage(null)}
            onUnauthorized={handleUnauthorized}
            onNavigateSection={(target) => activateTab(target)}
          /> : null}
          {setupComplete ? (
            <div role="tabpanel" id={panelId("agents")} aria-labelledby={tabId("agents")} hidden={activeTab !== "agents"}>
              {activeTab === "agents" ? <AIAgentsPanel apiBaseUrl={apiClient.baseUrl} /> : null}
            </div>
          ) : null}
          {setupComplete ? (
            <div role="tabpanel" id={panelId("usage")} aria-labelledby={tabId("usage")} hidden={activeTab !== "usage"}>
              {activeTab === "usage" ? <AgentUsagePanel apiBaseUrl={apiClient.baseUrl} /> : null}
            </div>
          ) : null}
          {setupComplete ? (
            <div
              role="tabpanel"
              id={panelId("insights")}
              aria-labelledby={tabId("insights")}
              hidden={activeTab !== "insights"}
            >
              {activeTab === "insights" ? (
                <EngineeringInsights apiBaseUrl={apiClient.baseUrl} />
              ) : null}
            </div>
          ) : null}
          <footer className="workspace-credit">
            <span>© {new Date().getFullYear()} Aakash Siwach. MIT License.</span>
            <span>Developed by <a href={AUTHOR_GITHUB_URL} target="_blank" rel="noreferrer">Aakash Siwach</a></span>
            <span>Powered by open-source technologies and GitHub APIs</span>
            <span className="workspace-credit-links">
              <a href={AUTHOR_GITHUB_URL} target="_blank" rel="noreferrer">GitHub profile</a>
              <a href={AUTHOR_LINKEDIN_URL} target="_blank" rel="noreferrer">LinkedIn</a>
              <a href={PROJECT_REPOSITORY_URL} target="_blank" rel="noreferrer">Project repository</a>
            </span>
          </footer>
              </div>
            </div>
          ) : null}
        </>
      ) : null}
    </>
  );
}
