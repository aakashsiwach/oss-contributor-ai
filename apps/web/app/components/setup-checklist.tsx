"use client";

import { useEffect } from "react";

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
  githubConnected: boolean;
  githubWriteAuthorized: boolean;
  onReauthorizeGitHub: () => void;
  onConfigureAgent: () => void;
  onSetupStatusChange: (complete: boolean, checked: boolean) => void;
};

/**
 * GitHub sign-in is the only required setup step. AI and write authorization
 * are optional capabilities surfaced here without blocking read/discovery access.
 */
export default function SetupChecklist({
  githubConnected,
  githubWriteAuthorized,
  onReauthorizeGitHub,
  onConfigureAgent,
  onSetupStatusChange,
}: SetupChecklistProps) {
  useEffect(() => {
    onSetupStatusChange(githubConnected, true);
  }, [githubConnected, onSetupStatusChange]);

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
              Configure Ollama or another provider only if you want AI-assisted planning
              and code generation. The core discovery and tracking features remain usable
              when AI is disabled or unavailable.
            </p>
            <button className="secondary" type="button" onClick={onConfigureAgent}>
              Configure optional AI assistance
            </button>
          </div>
        </li>
      </ol>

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
