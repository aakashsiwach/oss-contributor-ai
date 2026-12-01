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
  language?: string;
  topic?: string;
  minStars?: number;
  pushedAfter?: string;
  excludeArchived?: boolean;
  labels?: string[];
  repo?: string;
  noAssignee?: boolean;
  updatedAfter?: string;
};

export type DiscoveryFilters = {
  language: string;
  minStars: string;
  topic: string;
  excludeArchived: boolean;
  labels: string[];
  customLabel: string;
  repo: string;
  noAssignee: boolean;
  goodFirstIssuesOnly: boolean;
  helpWantedOnly: boolean;
};

export type ParsedApiError = {
  message: string;
  isRateLimit: boolean;
  retryAfterSeconds: number | null;
};

export const DEFAULT_API_BASE = "http://localhost:8000";
export const MAX_GITHUB_SEARCH_RESULTS = 1000;
export const MAX_PAGE_LIMIT = 100;
export const MAX_ISSUE_LABELS = 5;
export const TOPIC_REGEX = /^[a-z0-9][a-z0-9-]{0,49}$/;
export const REPOSITORY_REGEX = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$/;

export const DEFAULT_QUERY_BY_MODE: Record<SearchMode, string> = {
  issues: "good first issue",
  repositories: "language:python stars:>100",
};

export const DEFAULT_DISCOVERY_FILTERS: DiscoveryFilters = {
  language: "",
  minStars: "",
  topic: "",
  excludeArchived: false,
  labels: [],
  customLabel: "",
  repo: "",
  noAssignee: false,
  goodFirstIssuesOnly: false,
  helpWantedOnly: false,
};

export const LANGUAGE_OPTIONS: readonly { value: string; label: string }[] = [
  { value: "", label: "All languages" },
  { value: "python", label: "Python" },
  { value: "typescript", label: "TypeScript" },
  { value: "javascript", label: "JavaScript" },
  { value: "go", label: "Go" },
  { value: "rust", label: "Rust" },
  { value: "java", label: "Java" },
  { value: "cpp", label: "C++" },
  { value: "csharp", label: "C#" },
  { value: "ruby", label: "Ruby" },
];

export const MIN_STARS_OPTIONS: readonly { value: string; label: string }[] = [
  { value: "", label: "Any stars" },
  { value: "50", label: "50+ stars" },
  { value: "100", label: "100+ stars" },
  { value: "500", label: "500+ stars" },
  { value: "1000", label: "1,000+ stars" },
  { value: "5000", label: "5,000+ stars" },
];

export const ISSUE_LABEL_OPTIONS: readonly { value: string; label: string }[] = [
  { value: "good first issue", label: "Good first issue" },
  { value: "help wanted", label: "Help wanted" },
  { value: "bug", label: "Bug" },
  { value: "documentation", label: "Documentation" },
  { value: "enhancement", label: "Enhancement" },
];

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

  if (params.language?.trim()) {
    searchParams.set("language", params.language.trim());
  }

  if (params.mode === "repositories") {
    if (params.topic?.trim()) {
      searchParams.set("topic", params.topic.trim());
    }
    if (typeof params.minStars === "number" && Number.isFinite(params.minStars)) {
      searchParams.set("min_stars", String(params.minStars));
    }
    if (params.pushedAfter?.trim()) {
      searchParams.set("pushed_after", params.pushedAfter.trim());
    }
    if (params.excludeArchived) {
      searchParams.set("exclude_archived", "true");
    }
  } else {
    for (const label of (params.labels ?? []).slice(0, MAX_ISSUE_LABELS)) {
      const cleaned = sanitizeLabelFilter(label);
      if (cleaned) {
        searchParams.append("label", cleaned);
      }
    }
    if (params.repo?.trim()) {
      searchParams.set("repo", params.repo.trim());
    }
    if (params.noAssignee) {
      searchParams.set("no_assignee", "true");
    }
    if (params.updatedAfter?.trim()) {
      searchParams.set("updated_after", params.updatedAfter.trim());
    }
  }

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

export function sanitizeLabelFilter(rawLabel: string): string {
  return rawLabel
    .replace(/[\x00-\x1f\x7f"\\]/g, "")
    .trim();
}

export function formatLabelQualifier(label: string): string {
  const cleaned = sanitizeLabelFilter(label);
  if (!cleaned) {
    return "";
  }
  return /\s/.test(cleaned) ? `label:"${cleaned}"` : `label:${cleaned}`;
}

export function composeDiscoveryQuery(
  rawQuery: string,
  mode: SearchMode,
  filters: DiscoveryFilters,
): string {
  let base = rawQuery.trim();
  const qualifiers: string[] = [];

  if (filters.language) {
    base = base.replace(/(?:^|\s)language:[^\s]+/gi, " ").trim();
    qualifiers.push(`language:${filters.language}`);
  }

  if (mode === "repositories") {
    if (filters.minStars) {
      base = base.replace(/(?:^|\s)stars:[^\s]+/gi, " ").trim();
      qualifiers.push(`stars:>=${filters.minStars}`);
    }
    if (filters.topic.trim() && !/\btopic:/i.test(base)) {
      qualifiers.push(`topic:${filters.topic.trim().toLowerCase()}`);
    }
    if (filters.excludeArchived && !/\barchived:/i.test(base)) {
      qualifiers.push("archived:false");
    }
    if (filters.goodFirstIssuesOnly && !/\bgood-first-issues:/i.test(base)) {
      qualifiers.push("good-first-issues:>0");
    }
    if (filters.helpWantedOnly && !/\bhelp-wanted-issues:/i.test(base)) {
      qualifiers.push("help-wanted-issues:>0");
    }
  } else {
    const labelSet = new Set<string>();
    const requestedLabels: string[] = [];

    for (const rawLabel of [...filters.labels, filters.customLabel]) {
      const cleaned = sanitizeLabelFilter(rawLabel);
      if (!cleaned) {
        continue;
      }
      const key = cleaned.toLowerCase();
      if (!labelSet.has(key)) {
        labelSet.add(key);
        requestedLabels.push(cleaned);
      }
    }

    const loweredBase = base.toLowerCase();
    for (const label of requestedLabels) {
      const qualifier = formatLabelQualifier(label);
      const loweredQualifier = qualifier.toLowerCase();
      const unquoted = `label:${label.toLowerCase()}`;
      if (!loweredBase.includes(loweredQualifier) && !loweredBase.includes(unquoted)) {
        qualifiers.push(qualifier);
      }
    }
    if (filters.repo.trim() && !/\brepo:/i.test(base)) {
      qualifiers.push(`repo:${filters.repo.trim()}`);
    }
    if (filters.noAssignee && !/\bno:assignee\b/i.test(base)) {
      qualifiers.push("no:assignee");
    }
  }

  return [base, ...qualifiers].filter(Boolean).join(" ").trim();
}

export function countActiveFilters(filters: DiscoveryFilters, mode: SearchMode): number {
  let count = 0;
  if (filters.language) {
    count += 1;
  }
  if (mode === "repositories") {
    if (filters.minStars) {
      count += 1;
    }
    if (filters.topic.trim()) {
      count += 1;
    }
    if (filters.excludeArchived) {
      count += 1;
    }
    if (filters.goodFirstIssuesOnly) {
      count += 1;
    }
    if (filters.helpWantedOnly) {
      count += 1;
    }
  } else {
    const uniqueLabels = collectRequestedLabels(filters);
    count += uniqueLabels.length;
    if (filters.repo.trim()) {
      count += 1;
    }
    if (filters.noAssignee) {
      count += 1;
    }
  }
  return count;
}

export function hasActiveFilters(filters: DiscoveryFilters, mode: SearchMode): boolean {
  return countActiveFilters(filters, mode) > 0;
}

export function collectRequestedLabels(filters: DiscoveryFilters): string[] {
  const seen = new Set<string>();
  const labels: string[] = [];
  for (const rawLabel of [...filters.labels, filters.customLabel]) {
    const cleaned = sanitizeLabelFilter(rawLabel);
    if (!cleaned) {
      continue;
    }
    const key = cleaned.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      labels.push(cleaned);
    }
  }
  return labels;
}

export type StructuredSearchSpec = {
  query: string;
  language?: string;
  topic?: string;
  minStars?: number;
  excludeArchived?: boolean;
  labels?: string[];
  repo?: string;
  noAssignee?: boolean;
};

export function buildStructuredSearchSpec(
  rawQuery: string,
  mode: SearchMode,
  filters: DiscoveryFilters,
): { valid: true; spec: StructuredSearchSpec } | { valid: false; error: string } {
  let base = rawQuery.trim();
  const extraQualifiers: string[] = [];

  if (filters.language) {
    base = base.replace(/(?:^|\s)language:[^\s]+/gi, " ").trim();
  }

  if (mode === "repositories") {
    const topic = filters.topic.trim().toLowerCase();
    if (topic && !TOPIC_REGEX.test(topic)) {
      return {
        valid: false,
        error: "Topic must use lowercase letters, numbers, and hyphens (max 50 chars).",
      };
    }
    if (filters.minStars) {
      base = base.replace(/(?:^|\s)stars:[^\s]+/gi, " ").trim();
    }
    if (filters.goodFirstIssuesOnly && !/\bgood-first-issues:/i.test(base)) {
      extraQualifiers.push("good-first-issues:>0");
    }
    if (filters.helpWantedOnly && !/\bhelp-wanted-issues:/i.test(base)) {
      extraQualifiers.push("help-wanted-issues:>0");
    }

    const active = hasActiveFilters(filters, mode);
    const effectiveQ = [base, ...extraQualifiers].filter(Boolean).join(" ").trim() || (active ? "is:public" : "");
    const validated = validateSearchQuery(effectiveQ);
    if (!validated.valid) {
      return validated;
    }

    const parsedStars = filters.minStars ? Number.parseInt(filters.minStars, 10) : undefined;
    return {
      valid: true,
      spec: {
        query: validated.query,
        language: filters.language || undefined,
        topic: topic || undefined,
        minStars:
          typeof parsedStars === "number" && Number.isFinite(parsedStars)
            ? parsedStars
            : undefined,
        excludeArchived: filters.excludeArchived || undefined,
      },
    };
  }

  const repo = filters.repo.trim();
  if (repo && !REPOSITORY_REGEX.test(repo)) {
    return {
      valid: false,
      error: "Repository filter must be in owner/name format (for example, tiangolo/fastapi).",
    };
  }

  const requestedLabels = collectRequestedLabels(filters);
  if (requestedLabels.length > MAX_ISSUE_LABELS) {
    return {
      valid: false,
      error: `Select at most ${MAX_ISSUE_LABELS} issue labels at a time.`,
    };
  }

  const active = hasActiveFilters(filters, mode);
  const effectiveQ = base || (active ? "is:open" : "");
  const validated = validateSearchQuery(effectiveQ);
  if (!validated.valid) {
    return validated;
  }

  return {
    valid: true,
    spec: {
      query: validated.query,
      language: filters.language || undefined,
      labels: requestedLabels.length > 0 ? requestedLabels : undefined,
      repo: repo || undefined,
      noAssignee: filters.noAssignee || undefined,
    },
  };
}
