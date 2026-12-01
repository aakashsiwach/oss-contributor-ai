export type GitHubAuthStatus = "disconnected" | "connected" | "pending_contract";

export type GitHubUserSummary = {
  login: string;
  avatarUrl?: string;
  scopes?: string[];
};

export type GitHubAuthState = {
  status: GitHubAuthStatus;
  user: GitHubUserSummary | null;
  note: string;
};

export type GitHubAuthIntegration = {
  state: GitHubAuthState;
  onConnect?: () => void;
  onDisconnect?: () => void;
};

export const DEFAULT_GITHUB_AUTH_STATE: GitHubAuthState = {
  status: "pending_contract",
  user: null,
  note: "GitHub OAuth login and session endpoints are awaiting the Stage 1 backend authentication contract. Public discovery works without signing in.",
};
