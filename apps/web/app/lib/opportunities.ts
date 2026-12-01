import {
  extractRepoFullName,
  isSafeHttpUrl,
  type Issue,
  type Repository,
} from "./discovery";

export type OpportunityType = "repository" | "issue";
export type OpportunityFilter = "all" | OpportunityType;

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

export type CreateOpportunityRequest = Omit<SavedOpportunity, "id" | "saved_at">;

export type SavedOpportunityListResponse = {
  items: SavedOpportunity[];
  total_count: number;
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
    title: repo.full_name,
    repository_full_name: repo.full_name,
    html_url: repo.html_url,
    description: repo.description,
    language: repo.language,
    stargazers_count: repo.stargazers_count,
    issue_number: null,
    labels: [],
    comments: null,
    updated_at: repo.updated_at,
  };
}

export function issueToOpportunityRequest(issue: Issue): CreateOpportunityRequest {
  return {
    opportunity_type: "issue",
    github_id: issue.id,
    title: issue.title,
    repository_full_name: extractRepoFullName(issue.repository_url),
    html_url: issue.html_url,
    description: null,
    language: null,
    stargazers_count: null,
    issue_number: issue.number,
    labels: [...issue.labels],
    comments: issue.comments,
    updated_at: issue.updated_at,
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
  const htmlUrl = typeof record.html_url === "string" ? record.html_url.trim() : "";

  if (!title || !repoFullName || !isSafeHttpUrl(htmlUrl)) {
    throw new Error("Saved opportunity record is missing required repository/issue details.");
  }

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
    html_url: htmlUrl,
    description: asOptionalString(record.description),
    language: asOptionalString(record.language),
    stargazers_count: asOptionalCount(record.stargazers_count),
    issue_number: asOptionalCount(record.issue_number),
    labels,
    comments: asOptionalCount(record.comments),
    updated_at: asOptionalString(record.updated_at),
    saved_at: asOptionalString(record.saved_at),
  };
}

export function normalizeSavedOpportunityList(raw: unknown): SavedOpportunityListResponse {
  if (!raw || typeof raw !== "object" || !Array.isArray((raw as { items?: unknown }).items)) {
    throw new Error("API returned an unexpected saved opportunities list format.");
  }

  const record = raw as { items: unknown[]; total_count?: unknown };
  const items = record.items.map((item) => normalizeSavedOpportunity(item));
  const totalCount =
    typeof record.total_count === "number" && Number.isFinite(record.total_count)
      ? Math.max(items.length, Math.trunc(record.total_count))
      : items.length;

  return { items, total_count: totalCount };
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
