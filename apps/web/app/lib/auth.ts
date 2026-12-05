export type AuthConfig = {
  enabled: boolean;
  required: boolean;
};

export type AuthenticatedUser = {
  id: string;
  github_login: string;
  avatar_url: string | null;
  access_status: "pending" | "approved" | "rejected";
  is_admin: boolean;
  github_write_authorized: boolean;
};

export type GitHubAuthStatus =
  | "loading"
  | "disconnected"
  | "connected"
  | "pending_approval"
  | "rejected"
  | "disabled"
  /** The workspace API could not be reached (network error, 5xx, 503). Not a setup problem. */
  | "error"
  | "pending_contract";

export type GitHubUserSummary = {
  id?: string;
  login: string;
  avatarUrl?: string;
  scopes?: string[];
  isAdmin?: boolean;
};

export type GitHubAuthState = {
  status: GitHubAuthStatus;
  user: GitHubUserSummary | null;
  required?: boolean;
  note: string;
};

export type GitHubAuthIntegration = {
  state: GitHubAuthState;
  loginUrl?: string;
  isBusy?: boolean;
  onConnect?: () => void;
  onDisconnect?: () => void;
};

export const AUTH_ERROR_MESSAGES: Record<string, string> = {
  access_denied: "GitHub sign-in was cancelled. You can continue using public discovery or try again.",
  invalid_state: "Your sign-in session expired or could not be verified. Please start sign-in again.",
  authorization_failed: "GitHub did not complete authorization. Please try signing in again.",
  exchange_failed: "GitHub rejected the authorization code exchange. Please try again.",
  identity_failed: "Signed in with GitHub, but could not verify your account profile. Please retry.",
  github_unavailable: "GitHub could not be reached during sign-in. Please wait a moment and try again.",
};

export function formatAuthError(code: string | null | undefined): string | null {
  const cleaned = typeof code === "string" ? code.trim().toLowerCase() : "";
  if (!cleaned) {
    return null;
  }
  return (
    AUTH_ERROR_MESSAGES[cleaned] ??
    "GitHub sign-in could not be completed. Please try again."
  );
}

export const DEFAULT_GITHUB_AUTH_STATE: GitHubAuthState = {
  status: "disabled",
  user: null,
  required: false,
  note: "Public discovery is available now. The project owner must register the GitHub App once and configure its server-side credentials. After that, users can connect with one GitHub authorization click; no personal access token is needed.",
};

/** Backoff for automatic session re-checks after a transient failure: 2s, 4s, 8s … capped at 30s. */
export function authRetryDelayMs(attempt: number): number {
  return Math.min(30_000, 2_000 * 2 ** Math.max(0, attempt));
}
