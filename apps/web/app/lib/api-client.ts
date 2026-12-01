import {
  buildSearchUrl,
  DEFAULT_API_BASE,
  extractErrorMessage,
  type Issue,
  type Repository,
  type SearchRequestParams,
  type SearchResult,
} from "./discovery";
import {
  type CreateOpportunityRequest,
  normalizeSavedOpportunity,
  normalizeSavedOpportunityList,
  type OpportunityType,
  type SavedOpportunity,
  type SavedOpportunityListResponse,
} from "./opportunities";
import {
  type InspectRepositoryPayload,
  normalizeQualificationReport,
  normalizeRepoContext,
  normalizeRepoContextList,
  type QualificationReport,
  type RepoContextBundle,
  type RepoContextListResponse,
} from "./intelligence";

export class ApiClientError extends Error {
  readonly status: number | null;
  readonly isRateLimit: boolean;
  readonly retryAfterSeconds: number | null;
  readonly isConflict: boolean;
  readonly existingId: string | null;
  readonly isNotFound: boolean;
  readonly isServiceUnavailable: boolean;
  readonly isTimeout: boolean;
  readonly isNetworkError: boolean;

  constructor(
    message: string,
    options?: {
      status?: number | null;
      isRateLimit?: boolean;
      retryAfterSeconds?: number | null;
      existingId?: string | null;
      isNetworkError?: boolean;
    },
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = options?.status ?? null;
    this.isRateLimit = Boolean(options?.isRateLimit);
    this.retryAfterSeconds = options?.retryAfterSeconds ?? null;
    this.isConflict = this.status === 409;
    this.existingId = options?.existingId ?? null;
    this.isNotFound = this.status === 404 || this.status === 405;
    this.isServiceUnavailable = this.status === 503;
    this.isTimeout = this.status === 504;
    this.isNetworkError = Boolean(options?.isNetworkError);
  }
}

export type ApiClientOptions = {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
};

export type ListOpportunitiesParams = {
  page?: number;
  perPage?: number;
  type?: OpportunityType;
};

export type ApiClient = {
  baseUrl: string;
  searchRepositories: (
    params: Omit<SearchRequestParams, "mode">,
    signal?: AbortSignal,
  ) => Promise<SearchResult<Repository>>;
  searchIssues: (
    params: Omit<SearchRequestParams, "mode">,
    signal?: AbortSignal,
  ) => Promise<SearchResult<Issue>>;
  qualifyTarget: (
    githubUrl: string,
    signal?: AbortSignal,
  ) => Promise<QualificationReport>;
  listOpportunities: (
    paramsOrSignal?: ListOpportunitiesParams | AbortSignal,
    signal?: AbortSignal,
  ) => Promise<SavedOpportunityListResponse>;
  createOpportunity: (
    payload: CreateOpportunityRequest,
    signal?: AbortSignal,
  ) => Promise<SavedOpportunity>;
  deleteOpportunity: (id: string, signal?: AbortSignal) => Promise<void>;
  inspectRepository: (
    payload: InspectRepositoryPayload,
    signal?: AbortSignal,
  ) => Promise<RepoContextBundle>;
  listContexts: (
    params?: {
      repository_full_name?: string;
      opportunity_id?: string;
      page?: number;
      perPage?: number;
    },
    signal?: AbortSignal,
  ) => Promise<RepoContextListResponse>;
  getContext: (id: string, signal?: AbortSignal) => Promise<RepoContextBundle>;
  deleteContext: (id: string, signal?: AbortSignal) => Promise<void>;
};

export function resolveApiBaseUrl(configuredBase?: string): string {
  const rawBase =
    configuredBase !== undefined
      ? configuredBase
      : process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  const cleaned = rawBase.trim().replace(/\/+$/, "");
  return cleaned || DEFAULT_API_BASE;
}

function formatNetworkFailureMessage(err: unknown, fallbackContext: string): string {
  const raw = err instanceof Error ? err.message : "";
  if (
    err instanceof TypeError ||
    /failed to fetch|networkerror|load failed|fetch failed|econnrefused/i.test(raw)
  ) {
    return `Network error while contacting the API for ${fallbackContext}. Verify the backend is running, your internet connection is active, and CORS allows this origin.`;
  }
  return raw || `Unable to reach the API for ${fallbackContext}.`;
}

async function parseErrorResponse(
  response: Response,
  fallbackContext: string,
): Promise<ApiClientError> {
  const payload = await response.json().catch(() => null);
  const parsed = extractErrorMessage(
    response.status,
    payload,
    response.headers.get("Retry-After"),
  );

  const existingId =
    payload &&
    typeof payload === "object" &&
    "existing_id" in payload &&
    typeof (payload as { existing_id?: unknown }).existing_id === "string"
      ? ((payload as { existing_id: string }).existing_id || null)
      : null;

  if (response.status === 409 && parsed.message.startsWith("Search failed")) {
    return new ApiClientError("This opportunity is already saved.", {
      status: response.status,
      existingId,
    });
  }

  if (response.status === 503) {
    const fallback503 =
      "Saved opportunities storage is temporarily unavailable (503). Discovery search remains available.";
    return new ApiClientError(
      parsed.message.startsWith("Search failed")
        ? fallback503
        : `${parsed.message} Discovery search remains available.`,
      { status: response.status },
    );
  }

  if (
    (response.status === 404 || response.status === 405) &&
    parsed.message.startsWith("Search failed")
  ) {
    return new ApiClientError(
      `${fallbackContext} endpoint is unavailable on the API (${response.status}).`,
      { status: response.status },
    );
  }

  const message = parsed.message.startsWith("Search failed")
    ? `${fallbackContext} failed (${response.status}).`
    : parsed.message;

  return new ApiClientError(message, {
    status: response.status,
    isRateLimit: parsed.isRateLimit,
    retryAfterSeconds: parsed.retryAfterSeconds,
    existingId,
  });
}

async function requestJson(
  fetchImpl: typeof fetch,
  url: string,
  init: RequestInit,
  fallbackContext: string,
): Promise<unknown> {
  let response: Response;
  try {
    response = await fetchImpl(url, {
      cache: "no-store",
      ...init,
    });
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError(formatNetworkFailureMessage(err, fallbackContext), {
      isNetworkError: true,
    });
  }

  if (!response.ok) {
    throw await parseErrorResponse(response, fallbackContext);
  }

  if (response.status === 204) {
    return null;
  }

  try {
    return await response.json();
  } catch {
    throw new ApiClientError(`API returned invalid JSON for ${fallbackContext}.`, {
      status: response.status,
    });
  }
}

function isAbortSignal(value: unknown): value is AbortSignal {
  return Boolean(
    value &&
      typeof value === "object" &&
      "aborted" in value &&
      typeof (value as AbortSignal).addEventListener === "function",
  );
}

export function createApiClient(options?: ApiClientOptions): ApiClient {
  const baseUrl = resolveApiBaseUrl(options?.baseUrl);
  const fetchImpl = options?.fetchImpl ?? fetch;

  return {
    baseUrl,

    async searchRepositories(params, signal) {
      const url = buildSearchUrl(baseUrl, { ...params, mode: "repositories" });
      const data = await requestJson(fetchImpl, url, { method: "GET", signal }, "Repository search");
      if (!data || typeof data !== "object" || !Array.isArray((data as { items?: unknown }).items)) {
        throw new ApiClientError("API returned an unexpected repository search response.");
      }
      return data as SearchResult<Repository>;
    },

    async searchIssues(params, signal) {
      const url = buildSearchUrl(baseUrl, { ...params, mode: "issues" });
      const data = await requestJson(fetchImpl, url, { method: "GET", signal }, "Issue search");
      if (!data || typeof data !== "object" || !Array.isArray((data as { items?: unknown }).items)) {
        throw new ApiClientError("API returned an unexpected issue search response.");
      }
      return data as SearchResult<Issue>;
    },

    async listOpportunities(paramsOrSignal, maybeSignal) {
      const params: ListOpportunitiesParams = isAbortSignal(paramsOrSignal)
        ? {}
        : paramsOrSignal ?? {};
      const signal = isAbortSignal(paramsOrSignal) ? paramsOrSignal : maybeSignal;

      const searchParams = new URLSearchParams({
        page: String(params.page ?? 1),
        per_page: String(params.perPage ?? 100),
      });
      if (params.type) {
        searchParams.set("type", params.type);
      }

      const url = `${baseUrl}/api/v1/opportunities?${searchParams.toString()}`;
      const data = await requestJson(
        fetchImpl,
        url,
        { method: "GET", signal },
        "Saved opportunities",
      );
      try {
        return normalizeSavedOpportunityList(data);
      } catch (err) {
        throw new ApiClientError(
          err instanceof Error
            ? err.message
            : "Unexpected saved opportunities response format.",
        );
      }
    },

    async createOpportunity(payload, signal) {
      const url = `${baseUrl}/api/v1/opportunities`;
      const data = await requestJson(
        fetchImpl,
        url,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Save opportunity",
      );
      try {
        return normalizeSavedOpportunity(data);
      } catch (err) {
        throw new ApiClientError(
          err instanceof Error ? err.message : "Unexpected save opportunity response format.",
        );
      }
    },

    async deleteOpportunity(id, signal) {
      const trimmedId = id.trim();
      if (!trimmedId) {
        throw new ApiClientError("Cannot delete a saved opportunity without an ID.");
      }
      const url = `${baseUrl}/api/v1/opportunities/${encodeURIComponent(trimmedId)}`;
      let response: Response;
      try {
        response = await fetchImpl(url, {
          method: "DELETE",
          cache: "no-store",
          signal,
        });
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") {
          throw err;
        }
        throw new ApiClientError(formatNetworkFailureMessage(err, "Remove opportunity"), {
          isNetworkError: true,
        });
      }

      if (!response.ok) {
        throw await parseErrorResponse(response, "Remove opportunity");
      }
    },

    async qualifyTarget(githubUrl, signal) {
      const searchParams = new URLSearchParams({ github_url: githubUrl });
      const url = `${baseUrl}/api/v1/github/qualify?${searchParams.toString()}`;
      const data = await requestJson(
        fetchImpl,
        url,
        { method: "GET", signal },
        "Opportunity qualification",
      );
      try {
        return normalizeQualificationReport(data);
      } catch (err) {
        throw new ApiClientError(
          err instanceof Error
            ? err.message
            : "Unexpected qualification response format.",
        );
      }
    },

    async inspectRepository(payload, signal) {
      const url = `${baseUrl}/api/v1/contexts`;
      const data = await requestJson(
        fetchImpl,
        url,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Repository inspection",
      );
      try {
        return normalizeRepoContext(data);
      } catch (err) {
        throw new ApiClientError(
          err instanceof Error
            ? err.message
            : "Unexpected repository inspection response format.",
        );
      }
    },

    async listContexts(params, signal) {
      const searchParams = new URLSearchParams({
        page: String(params?.page ?? 1),
        per_page: String(params?.perPage ?? 20),
      });
      if (params?.repository_full_name) {
        searchParams.set("repository_full_name", params.repository_full_name);
      }
      if (params?.opportunity_id) {
        searchParams.set("opportunity_id", params.opportunity_id);
      }
      const url = `${baseUrl}/api/v1/contexts?${searchParams.toString()}`;
      const data = await requestJson(
        fetchImpl,
        url,
        { method: "GET", signal },
        "Repository contexts",
      );
      try {
        return normalizeRepoContextList(data);
      } catch (err) {
        throw new ApiClientError(
          err instanceof Error
            ? err.message
            : "Unexpected repository context list response format.",
        );
      }
    },

    async getContext(id, signal) {
      const trimmedId = id.trim();
      if (!trimmedId) {
        throw new ApiClientError("Context ID is required.");
      }
      const url = `${baseUrl}/api/v1/contexts/${encodeURIComponent(trimmedId)}`;
      const data = await requestJson(
        fetchImpl,
        url,
        { method: "GET", signal },
        "Repository context",
      );
      try {
        return normalizeRepoContext(data);
      } catch (err) {
        throw new ApiClientError(
          err instanceof Error
            ? err.message
            : "Unexpected repository context response format.",
        );
      }
    },

    async deleteContext(id, signal) {
      const trimmedId = id.trim();
      if (!trimmedId) {
        throw new ApiClientError("Context ID is required.");
      }
      const url = `${baseUrl}/api/v1/contexts/${encodeURIComponent(trimmedId)}`;
      let response: Response;
      try {
        response = await fetchImpl(url, {
          method: "DELETE",
          cache: "no-store",
          signal,
        });
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") {
          throw err;
        }
        throw new ApiClientError(
          formatNetworkFailureMessage(err, "Remove repository context"),
          { isNetworkError: true },
        );
      }
      if (!response.ok) {
        throw await parseErrorResponse(response, "Remove repository context");
      }
    },
  };
}
