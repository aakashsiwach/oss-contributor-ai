"use client";

import { useState } from "react";
import { DEFAULT_GITHUB_AUTH_STATE, type GitHubAuthIntegration } from "../lib/auth";

export type GitHubConnectionStatusProps = {
  integration?: GitHubAuthIntegration;
};

export default function GitHubConnectionStatus({
  integration,
}: GitHubConnectionStatusProps) {
  const [showDetails, setShowDetails] = useState(false);
  const auth = integration?.state ?? DEFAULT_GITHUB_AUTH_STATE;

  if (auth.status === "connected" && auth.user) {
    return (
      <div className="auth-status">
        <span className="status">
          <span className="dot" /> Connected as @{auth.user.login}
        </span>
        {integration?.onDisconnect && (
          <button
            type="button"
            className="auth-button"
            onClick={integration.onDisconnect}
          >
            Disconnect
          </button>
        )}
      </div>
    );
  }

  return (
    <div className="auth-status-wrapper">
      <div className="auth-status">
        <span className="status">
          <span className="dot" /> Stage 1 · Public discovery
        </span>
        {auth.status === "disconnected" && integration?.onConnect ? (
          <button
            type="button"
            className="auth-button"
            onClick={integration.onConnect}
          >
            Connect GitHub
          </button>
        ) : (
          <button
            type="button"
            className="auth-button"
            aria-expanded={showDetails}
            aria-controls="github-auth-readiness-note"
            onClick={() => setShowDetails((prev) => !prev)}
          >
            Connect GitHub (planned)
          </button>
        )}
      </div>
      {showDetails && (
        <p id="github-auth-readiness-note" className="auth-popover" role="status">
          {auth.note}
        </p>
      )}
    </div>
  );
}
