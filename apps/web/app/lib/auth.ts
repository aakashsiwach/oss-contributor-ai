export type AuthConfig = {
  enabled: boolean;
  required: boolean;
};

export type AuthenticatedUser = {
  id: string;
  github_login: string;
  avatar_url: string | null;
};

export type GitHubAuthStatus =
  | "loading"
  | "disconnected"
  | "connected"
  | "disabled"
  | "pending_contract";

export type GitHubUserSummary = {
  id?: string;
  login: string;
  avatarUrl?: string;
  scopes?: string[];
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
  note:
    "Public discovery works without signing in. To enable per-user sign-in, configure a GitHub OAuth App on the API server: GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, GITHUB_OAUTH_REDIRECT_URI, FRONTEND_URL, and TOKEN_ENCRYPTION_KEY. The callback URL must be https://oss-contributor-ai-api-docker.onrender.com/api/v1/auth/github/callback.",
};
