"use client";

import { useCallback, useEffect, useRef, useState } from "react";

type ProviderStatus = {
  provider: string;
  configured: boolean;
  enabled: boolean;
  last_validation_status: string;
  last_validated_at: string | null;
};

type AgentProfile = {
  role: string;
  name: string;
  configured: boolean;
  enabled: boolean;
  provider: string | null;
  model: string | null;
  last_test_run_status: string | null;
  last_test_run_at: string | null;
  allowed_tools: string[];
};

export function isProviderReady(provider: ProviderStatus): boolean {
  return (
    provider.configured &&
    provider.enabled &&
    provider.last_validation_status === "valid"
  );
}

export function hasReadyAgent(
  agents: AgentProfile[],
  readyProviders: ProviderStatus[],
): boolean {
  return agents.some((agent) => {
    if (
      agent.role !== "coding" ||
      !agent.enabled ||
      !agent.configured ||
      agent.last_test_run_status !== "completed" ||
      !agent.provider ||
      !agent.model ||
      !agent.allowed_tools.includes("repository.read") ||
      !agent.allowed_tools.includes("sandbox.write") ||
      !agent.last_test_run_at
    ) {
      return false;
    }
    const provider = readyProviders.find((item) => item.provider === agent.provider);
    if (!provider?.last_validated_at) return false;
    return Date.parse(agent.last_test_run_at) >= Date.parse(provider.last_validated_at);
  });
}

/** Window focus re-checks are skipped within this long of the last successful check. */
export const FOCUS_REFRESH_COOLDOWN_MS = 60_000;

/** True when a window-focus refresh should run (explicit "setup-updated" events always run). */
export function shouldRefreshOnFocus(lastSuccessAt: number | null, now: number): boolean {
  return lastSuccessAt === null || now - lastSuccessAt >= FOCUS_REFRESH_COOLDOWN_MS;
}

type SetupChecklistProps = {
  apiBaseUrl: string;
  githubConnected: boolean;
  githubWriteAuthorized: boolean;
  onReauthorizeGitHub: () => void;
  onConfigureAgent: () => void;
  onSetupStatusChange: (complete: boolean, checked: boolean, autonomousReady?: boolean) => void;
};

/**
 * GitHub sign-in is the only required setup step. AI readiness is checked
 * separately and never blocks the deterministic workspace.
 */
export default function SetupChecklist({
  apiBaseUrl,
  githubConnected,
  githubWriteAuthorized,
  onReauthorizeGitHub,
  onConfigureAgent,
  onSetupStatusChange,
}: SetupChecklistProps) {
  const lastSuccessAtRef = useRef<number | null>(null);
  const [aiReady, setAiReady] = useState(false);
  const [checkingAI, setCheckingAI] = useState(false);
  const [checkError, setCheckError] = useState("");

  const refreshOptionalAI = useCallback(async () => {
    setCheckingAI(true);
    try {
      const [modeResponse, providerResponse, agentResponse] = await Promise.all([
        fetch(apiBaseUrl + "/api/v1/ai/providers/status", {
          credentials: "include",
          cache: "no-store",
        }),
        fetch(apiBaseUrl + "/api/v1/ai/providers", {
          credentials: "include",
          cache: "no-store",
        }),
        fetch(apiBaseUrl + "/api/v1/ai/agents", {
          credentials: "include",
          cache: "no-store",
        }),
      ]);
      if (!modeResponse.ok || !providerResponse.ok || !agentResponse.ok) {
        throw new Error("Optional AI readiness could not be checked. The workspace remains available.");
      }
      const modeData = await modeResponse.json() as { execution_mode: string; enabled: boolean };
      const providerData = await providerResponse.json() as { items: ProviderStatus[] };
      const agentData = await agentResponse.json() as { items: AgentProfile[] };
      const readyProviders = providerData.items.filter(isProviderReady);
      const ready = modeData.enabled && readyProviders.length > 0 && hasReadyAgent(agentData.items, readyProviders);
      setAiReady(ready);
      setCheckError(
        modeData.enabled
          ? ""
          : "AI execution is disabled in FREE_MODE. Set EXECUTION_MODE=AI_MODE to enable optional agent workflows.",
      );
      lastSuccessAtRef.current = Date.now();
      onSetupStatusChange(githubConnected, true, ready && githubWriteAuthorized);
    } catch (cause) {
      setAiReady(false);
      setCheckError(cause instanceof Error ? cause.message : "Optional AI readiness could not be checked.");
      onSetupStatusChange(githubConnected, true, false);
    } finally {
      setCheckingAI(false);
    }
  }, [apiBaseUrl, githubConnected, githubWriteAuthorized, onSetupStatusChange]);

  useEffect(() => {
    onSetupStatusChange(githubConnected, true, false);
    void refreshOptionalAI();
    const refreshOnUpdate = () => void refreshOptionalAI();
    const refreshOnFocus = () => {
      if (shouldRefreshOnFocus(lastSuccessAtRef.current, Date.now())) void refreshOptionalAI();
    };
    window.addEventListener("oss-contributor-ai:setup-updated", refreshOnUpdate);
    window.addEventListener("focus", refreshOnFocus);
    return () => {
      window.removeEventListener("oss-contributor-ai:setup-updated", refreshOnUpdate);
      window.removeEventListener("focus", refreshOnFocus);
    };
  }, [githubConnected, onSetupStatusChange, refreshOptionalAI]);

  return (
    <section className="search-panel setup-checklist" aria-labelledby="setup-checklist-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">GITHUB CONNECTED · AI OPTIONAL</p>
          <h2 id="setup-checklist-title">Workspace setup</h2>
          <p>
            Connect GitHub to start. Repository and issue discovery, saved tasks,
            build tracking, PR tracking, and deterministic analysis do not require
            an AI provider.
          </p>
        </div>
        <span className={githubConnected ? "status-pill status-success" : "status-pill"}>
          {githubConnected ? "Workspace ready" : "Connect GitHub to continue"}
        </span>
      </div>

      <ol className="setup-checklist-steps">
        <li className={githubConnected ? "setup-step complete" : "setup-step"}>
          <span className="setup-step-number">{githubConnected ? "✓" : "1"}</span>
          <div>
            <strong>Connect your GitHub account</strong>
            <p>
              {githubConnected
                ? "Your private workspace is connected. You can discover repositories and manage contribution tasks."
                : "Sign in with GitHub to access your personal workspace and saved contribution data."}
            </p>
          </div>
        </li>
        <li className="setup-step">
          <span className="setup-step-number">+</span>
          <div>
            <strong>AI assistance (optional)</strong>
            <p>
              {aiReady
                ? "A provider and Coding agent are configured. Agent-driven contribution workflows are available when GitHub write access is granted."
                : "Configure Ollama or another provider only if you want AI-assisted planning and code generation. Core discovery and tracking remain usable without AI."}
            </p>
            <button className="secondary" type="button" onClick={onConfigureAgent}>
              {aiReady ? "Manage optional AI assistance" : "Configure optional AI assistance"}
            </button>
            <button className="secondary" type="button" disabled={checkingAI} onClick={() => void refreshOptionalAI()}>
              {checkingAI ? "Checking AI status…" : "Check optional AI status"}
            </button>
          </div>
        </li>
      </ol>

      {checkError ? <p className="hint" role="status">{checkError}</p> : null}
      {!githubWriteAuthorized ? (
        <div className="notice">
          <p>
            Read and discovery features are available without GitHub write access.
            Grant <code>public_repo</code> only when you want the platform to create
            contribution branches or pull requests.
          </p>
          <button className="secondary" type="button" onClick={onReauthorizeGitHub}>
            Grant GitHub write permission
          </button>
        </div>
      ) : (
        <p className="hint" role="status">
          GitHub public repository write access is available for authorized contribution actions.
        </p>
      )}
    </section>
  );
}
