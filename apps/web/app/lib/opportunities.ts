import {
  isSafeHttpUrl,
  type Issue,
  type Repository,
} from "./discovery";

export type OpportunityType = "repository" | "issue";
export type OpportunityFilter = "all" | OpportunityType;

/** UI model normalized from the backend's OpportunityResponse. */
export type SavedOpportunity = {
  id: string;
  opportunity_type: OpportunityType;
  github_id: number;
  title: string;
  repository_full_name: string;
  html_url: string;
  description: string | null;
  language: string | null;
  stargazers_count: number | null;
  issue_number: number | null;
  labels: string[];
  comments: number | null;
  updated_at: string | null;
  saved_at: string | null;
};

/** Exact POST /api/v1/opportunities request shape; backend rejects unknown fields. */
export type CreateOpportunityRequest = {
  opportunity_type: OpportunityType;
  github_id: number;
  github_url: string;
  title: string;
  description?: string | null;
  language?: string | null;
  labels?: string[];
  state?: "open" | "closed" | null;
};

export type SavedOpportunityListResponse = {
  items: SavedOpportunity[];
  total_count: number;
  page: number;
  per_page: number;
};

export function getOpportunityKey(
  opportunityType: OpportunityType,
  githubId: number,
): string {
  return `${opportunityType}:${githubId}`;
}

export function repositoryToOpportunityRequest(repo: Repository): CreateOpportunityRequest {
  return {
    opportunity_type: "repository",
    github_id: repo.id,
    github_url: repo.html_url,
    title: repo.full_name,
    description: repo.description,
    language: repo.language,
    labels: [],
  };
}

export function issueToOpportunityRequest(issue: Issue): CreateOpportunityRequest {
  return {
    opportunity_type: "issue",
    github_id: issue.id,
    github_url: issue.html_url,
    title: issue.title,
    labels: [...issue.labels],
    state: issue.state === "open" || issue.state === "closed" ? issue.state : undefined,
  };
}

function asOptionalString(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function asOptionalCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? Math.trunc(value)
    : null;
}

export function normalizeSavedOpportunity(raw: unknown): SavedOpportunity {
  if (!raw || typeof raw !== "object") {
    throw new Error("API returned an unexpected saved opportunity format.");
  }

  const record = raw as Record<string, unknown>;
  const rawId = record.id;
  const id =
    typeof rawId === "string"
      ? rawId.trim()
      : typeof rawId === "number" && Number.isFinite(rawId)
        ? String(rawId)
        : "";
  if (!id) {
    throw new Error("Saved opportunity record is missing a valid id.");
  }

  const opportunityType = record.opportunity_type;
  if (opportunityType !== "repository" && opportunityType !== "issue") {
    throw new Error("Saved opportunity record has an unsupported opportunity_type.");
  }

  const githubId = record.github_id;
  if (typeof githubId !== "number" || !Number.isFinite(githubId) || githubId <= 0) {
    throw new Error("Saved opportunity record is missing a valid github_id.");
  }

  const title = typeof record.title === "string" ? record.title.trim() : "";
  const repoFullName =
    typeof record.repository_full_name === "string"
      ? record.repository_full_name.trim()
      : "";
  const githubUrl = typeof record.github_url === "string" ? record.github_url.trim() : "";
  const issueNumber = asOptionalCount(record.issue_number);
  const createdAt = asOptionalString(record.created_at);

  if (!title || !repoFullName || !isSafeHttpUrl(githubUrl)) {
    throw new Error("Saved opportunity record is missing required repository/issue details.");
  }

  // The API's created_at is when the item was saved. Its updated_at is the
  // database record timestamp, not the source repository/issue update time.
  const rawLabels = Array.isArray(record.labels) ? record.labels : [];
  const labels = rawLabels.filter(
    (label): label is string => typeof label === "string" && label.trim().length > 0,
  );

  return {
    id,
    opportunity_type: opportunityType,
    github_id: Math.trunc(githubId),
    title,
    repository_full_name: repoFullName,
    html_url: githubUrl,
    description: asOptionalString(record.description),
    language: asOptionalString(record.language),
    stargazers_count: null,
    issue_number: issueNumber,
    labels,
    comments: null,
    updated_at: null,
    saved_at: createdAt,
  };
}

export function normalizeSavedOpportunityList(raw: unknown): SavedOpportunityListResponse {
  if (!raw || typeof raw !== "object" || !Array.isArray((raw as { items?: unknown }).items)) {
    throw new Error("API returned an unexpected saved opportunities list format.");
  }

  const record = raw as {
    items: unknown[];
    total_count?: unknown;
    page?: unknown;
    per_page?: unknown;
  };
  const items = record.items.map((item) => normalizeSavedOpportunity(item));
  const totalCount =
    typeof record.total_count === "number" && Number.isFinite(record.total_count)
      ? Math.max(items.length, Math.trunc(record.total_count))
      : items.length;
  const page =
    typeof record.page === "number" && Number.isFinite(record.page) && record.page >= 1
      ? Math.trunc(record.page)
      : 1;
  const perPage =
    typeof record.per_page === "number" &&
    Number.isFinite(record.per_page) &&
    record.per_page >= 1
      ? Math.trunc(record.per_page)
      : Math.max(items.length, 20);

  return { items, total_count: totalCount, page, per_page: perPage };
}

export function findSavedOpportunityMatch(
  saved: readonly SavedOpportunity[],
  opportunityType: OpportunityType,
  githubId: number,
): SavedOpportunity | undefined {
  return saved.find(
    (item) =>
      item.opportunity_type === opportunityType && item.github_id === githubId,
  );
}

export function filterSavedOpportunities(
  saved: readonly SavedOpportunity[],
  filter: OpportunityFilter,
): SavedOpportunity[] {
  if (filter === "all") {
    return [...saved];
  }
  return saved.filter((item) => item.opportunity_type === filter);
}
