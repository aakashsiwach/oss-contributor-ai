export type SearchMode = "repositories" | "issues";
export type RepositorySort = "updated" | "stars" | "forks" | "help-wanted-issues";
export type IssueSort = "updated" | "comments" | "created";
export type SortField = RepositorySort | IssueSort;
export type SortOrder = "desc" | "asc";

export type Repository = {
  id: number;
  full_name: string;
  description: string | null;
  html_url: string;
  language: string | null;
  stargazers_count: number;
  open_issues_count: number;
  updated_at: string | null;
};

export type Issue = {
  id: number;
  number: number;
  title: string;
  html_url: string;
  state: string;
  repository_url: string;
  labels: string[];
  comments: number;
  updated_at: string | null;
};

export type SearchResult<T> = {
  total_count: number;
  page?: number;
  per_page?: number;
  incomplete_results?: boolean;
  items: T[];
};

export type SearchRequestParams = {
  mode: SearchMode;
  query: string;
  page: number;
  perPage: number;
  sort: SortField;
  order: SortOrder;
};

export type ParsedApiError = {
  message: string;
  isRateLimit: boolean;
  retryAfterSeconds: number | null;
};

export const DEFAULT_API_BASE = "http://localhost:8000";
export const MAX_GITHUB_SEARCH_RESULTS = 1000;
export const MAX_PAGE_LIMIT = 100;

export const DEFAULT_QUERY_BY_MODE: Record<SearchMode, string> = {
  issues: "good first issue",
  repositories: "language:python stars:>100",
};

export const SORT_OPTIONS_BY_MODE: Record<
  SearchMode,
  readonly { value: SortField; label: string }[]
> = {
  issues: [
    { value: "updated", label: "Recently updated" },
    { value: "comments", label: "Most commented" },
    { value: "created", label: "Newest created" },
  ],
  repositories: [
    { value: "updated", label: "Recently updated" },
    { value: "stars", label: "Most stars" },
    { value: "forks", label: "Most forks" },
    { value: "help-wanted-issues", label: "Help wanted issues" },
  ],
};

export const EXAMPLE_QUERIES: readonly {
  label: string;
  query: string;
  mode: SearchMode;
}[] = [
  { label: "good first issue", query: "good first issue", mode: "issues" },
  {
    label: "help wanted language:javascript",
    query: "help wanted language:javascript",
    mode: "issues",
  },
  {
    label: "popular Python repos",
    query: "language:python stars:>500",
    mode: "repositories",
  },
];

export function validateSearchQuery(
  rawQuery: string,
): { valid: true; query: string } | { valid: false; error: string } {
  const cleaned = rawQuery.trim();
  if (/[\x00-\x1f\x7f]/.test(cleaned)) {
    return { valid: false, error: "Search query must not contain control characters." };
  }
  if (cleaned.length < 2) {
    return {
      valid: false,
      error: "Please enter at least 2 non-whitespace characters.",
    };
  }
  if (cleaned.length > 200) {
    return {
      valid: false,
      error: "Search query must be 200 characters or fewer.",
    };
  }
  return { valid: true, query: cleaned };
}

export function buildSearchUrl(apiBase: string, params: SearchRequestParams): string {
  const base = apiBase.trim().replace(/\/+$/, "") || DEFAULT_API_BASE;
  const searchParams = new URLSearchParams({
    q: params.query,
    per_page: String(params.perPage),
    page: String(params.page),
    sort: params.sort,
    order: params.order,
  });
  return `${base}/api/v1/github/${params.mode}?${searchParams.toString()}`;
}

export function computeMaxPage(totalCount: number, perPage: number): number {
  if (perPage <= 0) {
    return 1;
  }
  const offsetCap = Math.min(
    MAX_PAGE_LIMIT,
    Math.floor((MAX_GITHUB_SEARCH_RESULTS - 1) / perPage) + 1,
  );
  if (totalCount <= 0) {
    return 1;
  }
  return Math.max(1, Math.min(Math.ceil(totalCount / perPage), offsetCap));
}

export function extractErrorMessage(
  status: number,
  payload: unknown,
  retryAfterHeader?: string | null,
): ParsedApiError {
  const parsedRetry =
    retryAfterHeader && /^\d+$/.test(retryAfterHeader.trim())
      ? Number.parseInt(retryAfterHeader.trim(), 10)
      : null;

  let detailMessage = "";
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail?: unknown }).detail;
    if (typeof detail === "string") {
      detailMessage = detail;
    } else if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0];
      if (first && typeof first === "object" && "msg" in first) {
        const msg = (first as { msg?: unknown }).msg;
        if (typeof msg === "string") {
          detailMessage = msg;
        }
      }
    }
  }

  if (status === 429) {
    const fallback =
      parsedRetry && parsedRetry > 0
        ? `GitHub API rate limit exceeded. Retry after ${parsedRetry} seconds.`
        : "GitHub API rate limit exceeded. Please wait a moment and try again.";
    return {
      message: detailMessage || fallback,
      isRateLimit: true,
      retryAfterSeconds: parsedRetry && parsedRetry > 0 ? parsedRetry : null,
    };
  }

  return {
    message: detailMessage || `Search failed (${status}).`,
    isRateLimit: false,
    retryAfterSeconds: null,
  };
}

export function extractRepoFullName(repositoryUrl: string): string {
  const prefix = "https://api.github.com/repos/";
  if (repositoryUrl.startsWith(prefix)) {
    return repositoryUrl.slice(prefix.length) || repositoryUrl;
  }
  return repositoryUrl;
}

export function isSafeHttpUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === "https:" || parsed.protocol === "http:";
  } catch {
    return false;
  }
}

export function formatUpdatedDate(isoDate: string | null): string {
  if (!isoDate) {
    return "unknown";
  }
  const timestamp = Date.parse(isoDate);
  if (Number.isNaN(timestamp)) {
    return "unknown";
  }
  return new Date(timestamp).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}
