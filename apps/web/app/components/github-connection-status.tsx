"use client";

import { useState } from "react";
import { DEFAULT_GITHUB_AUTH_STATE, type GitHubAuthIntegration } from "../lib/auth";
import { isSafeHttpUrl } from "../lib/discovery";

export type GitHubConnectionStatusProps = {
  integration?: GitHubAuthIntegration;
};

export default function GitHubConnectionStatus({
  integration,
}: GitHubConnectionStatusProps) {
  const [showDetails, setShowDetails] = useState(false);
  const auth = integration?.state ?? DEFAULT_GITHUB_AUTH_STATE;
  const loginUrl = integration?.loginUrl;
  const isBusy = Boolean(integration?.isBusy);

  if ((auth.status === "connected" || auth.status === "pending_approval" || auth.status === "rejected") && auth.user) {
    const avatarUrl =
      auth.user.avatarUrl && isSafeHttpUrl(auth.user.avatarUrl) ? auth.user.avatarUrl : null;
    return (
      <div className="auth-status">
        <span className="status auth-user">
          {avatarUrl ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={avatarUrl}
              alt=""
              width={18}
              height={18}
              className="auth-avatar"
            />
          ) : (
            <span className="dot" />
          )}
          @{auth.user.login}
        </span>
        {integration?.onDisconnect && (
          <button
            type="button"
            className="auth-button"
            disabled={isBusy}
            onClick={integration.onDisconnect}
          >
            {isBusy ? "Signing out…" : "Sign out"}
          </button>
        )}
      </div>
    );
  }

  if (auth.status === "loading") {
    return (
      <div className="auth-status">
        <span className="status">
          <span className="dot" /> Checking session…
        </span>
      </div>
    );
  }

  if (auth.status === "disconnected") {
    return (
      <div className="auth-status">
        <span className="status">
          <span className="dot" />{" "}
          {auth.required ? "Sign-in required" : "Public discovery"}
        </span>
        {loginUrl ? (
          <a className="auth-button" href={loginUrl}>
            Sign in with GitHub
          </a>
        ) : integration?.onConnect ? (
          <button
            type="button"
            className="auth-button"
            disabled={isBusy}
            onClick={integration.onConnect}
          >
            Sign in with GitHub
          </button>
        ) : null}
      </div>
    );
  }

  return (
    <div className="auth-status-wrapper">
      <div className="auth-status">
        <span className="status">
          <span className="dot" /> {auth.status === "disabled" ? "Sign-in unavailable" : "Public discovery"}
          <span className="sr-only">GitHub auth status</span>
        </span>
        <button
          type="button"
          className="auth-button"
          aria-expanded={showDetails}
          aria-controls="github-auth-readiness-note"
          onClick={() => setShowDetails((prev) => !prev)}
        >
          {auth.status === "disabled" ? "GitHub setup required" : "Connect GitHub"}
        </button>
      </div>
      {auth.status === "disabled" && (
        <div className="auth-popover" role="status">
          <p>{auth.note}</p>
          <a className="auth-button" href="https://github.com/aakashsiwach/oss-contributor-ai/blob/main/docs/github-connected-app.md" target="_blank" rel="noopener noreferrer">
            View one-time app setup
          </a>
        </div>
      )}
      {showDetails && (
        <p id="github-auth-readiness-note" className="auth-popover" role="status">
          {auth.note}
        </p>
      )}
    </div>
  );
}
