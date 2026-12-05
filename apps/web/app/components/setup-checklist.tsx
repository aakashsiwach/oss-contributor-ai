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

type SetupChecklistProps = {
  apiBaseUrl: string;
  githubConnected: boolean;
  githubWriteAuthorized: boolean;
  onReauthorizeGitHub: () => void;
  onConfigureAgent: () => void;
  onSetupStatusChange: (complete: boolean, checked: boolean) => void;
};

/** Window focus re-checks are skipped within this long of the last successful check. */
export const FOCUS_REFRESH_COOLDOWN_MS = 60_000;

/** True when a window-focus refresh should run (explicit "setup-updated" events always run). */
export function shouldRefreshOnFocus(lastSuccessAt: number | null, now: number): boolean {
  return lastSuccessAt === null || now - lastSuccessAt >= FOCUS_REFRESH_COOLDOWN_MS;
}

export default function SetupChecklist({
  apiBaseUrl,
  githubConnected,
  githubWriteAuthorized,
  onReauthorizeGitHub,
  onConfigureAgent,
  onSetupStatusChange,
}: SetupChecklistProps) {
  const [loading, setLoading] = useState(true);
  const [providersReady, setProvidersReady] = useState(false);
  const [agentsReady, setAgentsReady] = useState(false);
  const [error, setError] = useState("");
  // Last successfully verified result. A transient API failure (rate limit, cold start,
  // network blip) must not lock an already-configured user out of the workspace.
  const lastVerifiedCompleteRef = useRef<boolean | null>(null);
  const lastSuccessAtRef = useRef<number | null>(null);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const [providerResponse, agentResponse] = await Promise.all([
        fetch(apiBaseUrl + "/api/v1/ai/providers", {
          credentials: "include",
          cache: "no-store",
          signal,
        }),
        fetch(apiBaseUrl + "/api/v1/ai/agents", {
          credentials: "include",
          cache: "no-store",
          signal,
        }),
      ]);
      if (!providerResponse.ok || !agentResponse.ok) {
        throw new Error("Could not verify AI setup. Open AI Agents & Models to retry.");
      }
      const providerData = await providerResponse.json() as { items: ProviderStatus[] };
      const agentData = await agentResponse.json() as { items: AgentProfile[] };
      if (signal?.aborted) return;

      const readyProviders = providerData.items.filter(isProviderReady);
      const agentsReady = hasReadyAgent(agentData.items, readyProviders);
      setProvidersReady(readyProviders.length > 0);
      setAgentsReady(agentsReady);
      setError("");
      const verifiedComplete = githubConnected && githubWriteAuthorized && readyProviders.length > 0 && agentsReady;
      lastVerifiedCompleteRef.current = verifiedComplete;
      lastSuccessAtRef.current = Date.now();
      onSetupStatusChange(verifiedComplete, true);
    } catch (cause) {
      if (cause instanceof Error && cause.name === "AbortError") return;
      setError(cause instanceof Error ? cause.message : "Could not verify setup.");
      // Keep the last verified state; only report incomplete if setup was never verified.
      if (lastVerifiedCompleteRef.current !== true) onSetupStatusChange(false, true);
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [apiBaseUrl, githubConnected, githubWriteAuthorized, onSetupStatusChange]);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    // Alt-tabbing back should not re-fetch providers/agents every time.
    const refreshOnFocus = () => {
      if (shouldRefreshOnFocus(lastSuccessAtRef.current, Date.now())) void refresh();
    };
    const refreshOnUpdate = () => void refresh();
    window.addEventListener("focus", refreshOnFocus);
    window.addEventListener("oss-contributor-ai:setup-updated", refreshOnUpdate);
    return () => {
      controller.abort();
      window.removeEventListener("focus", refreshOnFocus);
      window.removeEventListener("oss-contributor-ai:setup-updated", refreshOnUpdate);
    };
  }, [refresh]);

  const aiSetupComplete = providersReady && agentsReady;
  const complete = githubConnected && githubWriteAuthorized && aiSetupComplete;

  return (
    <section className={`search-panel setup-checklist${complete ? " is-complete" : ""}`} aria-labelledby="setup-checklist-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">GET STARTED · TWO REQUIRED STEPS</p>
          <h2 id="setup-checklist-title">Workspace setup</h2>
          <p>
            Connect GitHub, then configure at least one AI agent. After setup, the contribution
            workflow can run through discovery, implementation, validation, and one draft PR.
          </p>
        </div>
        <span className={complete ? "status-pill status-success" : "status-pill"}>
          {loading ? "Checking setup…" : complete ? "Setup complete" : "Setup incomplete"}
        </span>
      </div>

      <ol className="setup-checklist-steps">
        <li className={githubConnected && githubWriteAuthorized ? "setup-step complete" : "setup-step"}>
          <span className="setup-step-number">{githubConnected && githubWriteAuthorized ? "✓" : "1"}</span>
          <div>
            <strong>Connect your GitHub account</strong>
            <p>
              {!githubConnected
                ? "Authorize GitHub to discover repositories and create a contribution branch and PR."
                : githubWriteAuthorized
                  ? "Connected with public repository write access. The platform can create contribution branches and PRs."
                  : "Connected, but public repository write access is missing. Reauthorize with the public_repo permission."}
            </p>
          </div>
        </li>
        <li className={aiSetupComplete ? "setup-step complete" : "setup-step"}>
          <span className="setup-step-number">{aiSetupComplete ? "✓" : "2"}</span>
          <div>
            <strong>Set up your AI agent</strong>
            <p>
              {aiSetupComplete
                ? "A provider is validated and the Coding agent has passed its configuration test."
                : "Connect and validate a model provider, configure the Coding agent with repository.read and sandbox.write, then run its test successfully."}
            </p>
          </div>
        </li>
      </ol>

      {error ? (
        <div className="notice error" role="alert">
          <p>{error}</p>
          {aiSetupComplete ? (
            <button className="secondary" type="button" onClick={() => void refresh()}>
              Check setup again
            </button>
          ) : null}
        </div>
      ) : null}
      {!githubWriteAuthorized ? (
        <div className="actions">
          <button className="primary" type="button" onClick={onReauthorizeGitHub}>
            Grant GitHub write permission
          </button>
        </div>
      ) : null}
      {!aiSetupComplete ? (
        <div className="actions">
          <button className="primary" type="button" onClick={onConfigureAgent}>
            Configure AI agent
          </button>
          <button className="secondary" type="button" onClick={() => void refresh()}>
            Check setup again
          </button>
        </div>
      ) : (
        <p className="hint" role="status">
          {complete
            ? "Both required setup activities are complete. You can now start a contribution."
            : "Complete GitHub write authorization to unlock autonomous contribution submission."}
        </p>
      )}
    </section>
  );
}
