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
  type SavedOpportunity,
  type SavedOpportunityListResponse,
} from "./opportunities";

export class ApiClientError extends Error {
  readonly status: number | null;
  readonly isRateLimit: boolean;
  readonly retryAfterSeconds: number | null;
  readonly isConflict: boolean;
  readonly isNotFound: boolean;

  constructor(
    message: string,
    options?: {
      status?: number | null;
      isRateLimit?: boolean;
      retryAfterSeconds?: number | null;
    },
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = options?.status ?? null;
    this.isRateLimit = Boolean(options?.isRateLimit);
    this.retryAfterSeconds = options?.retryAfterSeconds ?? null;
    this.isConflict = this.status === 409;
    this.isNotFound = this.status === 404 || this.status === 405;
  }
}

export type ApiClientOptions = {
  baseUrl?: string;
  fetchImpl?: typeof fetch;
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
  listOpportunities: (signal?: AbortSignal) => Promise<SavedOpportunityListResponse>;
  createOpportunity: (
    payload: CreateOpportunityRequest,
    signal?: AbortSignal,
  ) => Promise<SavedOpportunity>;
  deleteOpportunity: (id: string, signal?: AbortSignal) => Promise<void>;
};

export function resolveApiBaseUrl(configuredBase?: string): string {
  const rawBase =
    configuredBase !== undefined
      ? configuredBase
      : process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
  const cleaned = rawBase.trim().replace(/\/+$/, "");
  return cleaned || DEFAULT_API_BASE;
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

  if (response.status === 409 && parsed.message.startsWith("Search failed")) {
    return new ApiClientError("This opportunity is already saved.", {
      status: response.status,
    });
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
    throw new ApiClientError(
      err instanceof Error ? err.message : `Unable to reach the API for ${fallbackContext}.`,
    );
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

    async listOpportunities(signal) {
      const url = `${baseUrl}/api/v1/opportunities`;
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
        throw new ApiClientError(
          err instanceof Error ? err.message : "Unable to reach the API to remove opportunity.",
        );
      }

      if (!response.ok) {
        throw await parseErrorResponse(response, "Remove opportunity");
      }
    },
  };
}
