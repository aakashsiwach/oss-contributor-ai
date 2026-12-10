import {
  type AuthConfig,
  type AuthenticatedUser,
} from "./auth";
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
import {
  type BackgroundJob,
  type BackgroundJobListResponse,
  type ContributionPullRequest,
  type CreateTaskPayload,
  type MetricsSummary,
  type ReadinessSummary,
  type SandboxQuotaSummary,
  normalizeTaskDetail,
  normalizeWorkflowDetail,
  normalizeTaskList,
  type PlanTaskPayload,
  type TaskDetail,
  type WorkflowDetail,
  type TaskListResponse,
  type UserPreferences,
  type UserPreferenceUpdatePayload,
} from "./tasks";

export const CSRF_HEADER_NAME = "X-Requested-With";
export const CSRF_HEADER_VALUE = "oss-contributor-ai";

const STATE_CHANGING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiClientError extends Error {
  readonly status: number | null;
  readonly isRateLimit: boolean;
  readonly retryAfterSeconds: number | null;
  readonly isUnauthorized: boolean;
  readonly isForbidden: boolean;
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
    this.isUnauthorized = this.status === 401;
    this.isForbidden = this.status === 403;
    this.isConflict = this.status === 409;
    this.existingId = options?.existingId ?? null;
    this.isNotFound = this.status === 404 || this.status === 405;
    this.isServiceUnavailable = this.status === 503;
    this.isTimeout = this.status === 504;
    this.isNetworkError = Boolean(options?.isNetworkError);
  }
}

export type AIExecutionStatus = { execution_mode: "FREE_MODE" | "AI_MODE"; enabled: boolean };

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
  getAuthConfig: (signal?: AbortSignal) => Promise<AuthConfig>;
  getCurrentUser: (signal?: AbortSignal) => Promise<AuthenticatedUser | null>;
  logout: (signal?: AbortSignal) => Promise<void>;
  getGitHubLoginUrl: () => string;
  createTask: (payload: CreateTaskPayload, signal?: AbortSignal) => Promise<TaskDetail>;
  listTasks: (
    params?: { state?: string; repository_full_name?: string; page?: number; perPage?: number },
    signal?: AbortSignal,
  ) => Promise<TaskListResponse>;
  getTask: (taskId: string, signal?: AbortSignal) => Promise<TaskDetail>;
  startWorkflow: (taskId: string, signal?: AbortSignal) => Promise<WorkflowDetail>;
  getWorkflow: (taskId: string, signal?: AbortSignal) => Promise<WorkflowDetail>;
  pauseWorkflow: (taskId: string, signal?: AbortSignal) => Promise<WorkflowDetail>;
  resumeWorkflow: (taskId: string, signal?: AbortSignal) => Promise<WorkflowDetail>;
  retryWorkflow: (taskId: string, signal?: AbortSignal) => Promise<WorkflowDetail>;
  retryFailedWorkflowStage: (taskId: string, signal?: AbortSignal) => Promise<WorkflowDetail>;
  planTask: (
    taskId: string,
    payload?: PlanTaskPayload,
    signal?: AbortSignal,
  ) => Promise<TaskDetail>;
  executeTask: (
    taskId: string,
    agent?: string,
    signal?: AbortSignal,
  ) => Promise<TaskDetail>;
  validateTask: (taskId: string, signal?: AbortSignal) => Promise<TaskDetail>;
  retryTask: (taskId: string, signal?: AbortSignal) => Promise<TaskDetail>;
  cancelTask: (taskId: string, signal?: AbortSignal) => Promise<TaskDetail>;
  deleteTask: (taskId: string, signal?: AbortSignal) => Promise<void>;
  approveTask: (
    taskId: string,
    payload: {
      patch_sha256: string;
      comment?: string;
      waive_validation?: boolean;
      waiver_reason?: string | null;
    },
    signal?: AbortSignal,
  ) => Promise<TaskDetail>;
  rejectTask: (taskId: string, comment: string, signal?: AbortSignal) => Promise<TaskDetail>;
  reviseTask: (taskId: string, comment: string, signal?: AbortSignal) => Promise<TaskDetail>;
  createPullRequest: (
    taskId: string,
    payload: { title: string; body?: string; branch_name?: string; base_branch?: string },
    signal?: AbortSignal,
  ) => Promise<ContributionPullRequest>;
  syncPullRequest: (prId: string, signal?: AbortSignal) => Promise<ContributionPullRequest>;
  getPreferences: (signal?: AbortSignal) => Promise<UserPreferences>;
  updatePreferences: (
    payload: UserPreferenceUpdatePayload,
    signal?: AbortSignal,
  ) => Promise<UserPreferences>;
  listJobs: (
    params?: { page?: number; perPage?: number },
    signal?: AbortSignal,
  ) => Promise<BackgroundJobListResponse>;
  activateAutonomousWorkflow: (signal?: AbortSignal) => Promise<BackgroundJob>;
  enqueueJob: (
    payload: {
      job_type: BackgroundJob["job_type"];
      idempotency_key?: string;
      payload?: Record<string, unknown>;
    },
    signal?: AbortSignal,
  ) => Promise<BackgroundJob>;
  runNextJob: (signal?: AbortSignal) => Promise<BackgroundJob | null>;
  cancelJob: (jobId: string, signal?: AbortSignal) => Promise<BackgroundJob>;
  getMetrics: (signal?: AbortSignal) => Promise<MetricsSummary>;
  getSandboxQuota: (signal?: AbortSignal) => Promise<SandboxQuotaSummary>;
  getReadiness: (signal?: AbortSignal) => Promise<ReadinessSummary>;
  getAIExecutionStatus: (signal?: AbortSignal) => Promise<AIExecutionStatus>;
};

export function resolveApiBaseUrl(configuredBase?: string): string {
  if (configuredBase === undefined && process.env.NEXT_PUBLIC_USE_API_PROXY === "true") {
    return "";
  }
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

  if (response.status === 401 && parsed.message.startsWith("Search failed")) {
    return new ApiClientError("Authentication required. Please sign in with GitHub.", {
      status: response.status,
    });
  }

  if (response.status === 403 && parsed.message.startsWith("Search failed")) {
    return new ApiClientError(
      "Request could not be verified. Please refresh the page and try again.",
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

function buildRequestInit(init: RequestInit): RequestInit {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  if (STATE_CHANGING_METHODS.has(method) && !headers.has(CSRF_HEADER_NAME)) {
    headers.set(CSRF_HEADER_NAME, CSRF_HEADER_VALUE);
  }
  return {
    cache: "no-store",
    credentials: "include",
    ...init,
    headers,
  };
}

async function requestVoid(
  fetchImpl: typeof fetch,
  url: string,
  method: "POST" | "DELETE",
  signal: AbortSignal | undefined,
  fallbackContext: string,
): Promise<void> {
  let response: Response;
  try {
    response = await fetchImpl(url, buildRequestInit({ method, signal }));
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
}

async function requestJson(
  fetchImpl: typeof fetch,
  url: string,
  init: RequestInit,
  fallbackContext: string,
  acceptedErrorStatuses: number[] = [],
): Promise<unknown> {
  let response: Response;
  try {
    response = await fetchImpl(url, buildRequestInit(init));
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      throw err;
    }
    throw new ApiClientError(formatNetworkFailureMessage(err, fallbackContext), {
      isNetworkError: true,
    });
  }

  if (!response.ok && !acceptedErrorStatuses.includes(response.status)) {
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
      await requestVoid(
        fetchImpl,
        `${baseUrl}/api/v1/opportunities/${encodeURIComponent(trimmedId)}`,
        "DELETE",
        signal,
        "Remove opportunity",
      );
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
      await requestVoid(
        fetchImpl,
        `${baseUrl}/api/v1/contexts/${encodeURIComponent(trimmedId)}`,
        "DELETE",
        signal,
        "Remove repository context",
      );
    },

    async getAuthConfig(signal) {
      const url = `${baseUrl}/api/v1/auth/config`;
      const data = await requestJson(fetchImpl, url, { method: "GET", signal }, "Auth config");
      if (
        !data ||
        typeof data !== "object" ||
        typeof (data as { enabled?: unknown }).enabled !== "boolean" ||
        typeof (data as { required?: unknown }).required !== "boolean"
      ) {
        throw new ApiClientError("API returned an unexpected auth configuration response.");
      }
      return {
        enabled: (data as AuthConfig).enabled,
        required: (data as AuthConfig).required,
      };
    },

    async getCurrentUser(signal) {
      const fetchSession = async (path: string) => {
        try {
          return await fetchImpl(`${baseUrl}${path}`, buildRequestInit({ method: "GET", signal }));
        } catch (err) {
          if (err instanceof Error && err.name === "AbortError") {
            throw err;
          }
          throw new ApiClientError(formatNetworkFailureMessage(err, "Current user session"), {
            isNetworkError: true,
          });
        }
      };
      const normalizeUser = (data: Partial<AuthenticatedUser> | null | undefined): AuthenticatedUser => {
        if (!data || typeof data.id !== "string" || typeof data.github_login !== "string") {
          throw new ApiClientError("API returned an unexpected user session response.");
        }
        return {
          id: data.id,
          github_login: data.github_login,
          avatar_url: typeof data.avatar_url === "string" ? data.avatar_url : null,
          access_status: data.access_status === "pending" || data.access_status === "rejected" ? data.access_status : "approved",
          is_admin: data.is_admin === true,
          github_write_authorized: data.github_write_authorized === true,
        };
      };

      // /auth/session answers 200 with user=null when signed out, so an anonymous
      // visit does not log a 401 in the browser console.
      const sessionResponse = await fetchSession("/api/v1/auth/session");
      if (sessionResponse.status !== 404) {
        if (!sessionResponse.ok) {
          throw await parseErrorResponse(sessionResponse, "Current user session");
        }
        const session = (await sessionResponse.json()) as {
          authenticated?: boolean;
          user?: Partial<AuthenticatedUser> | null;
        };
        return session?.authenticated && session.user ? normalizeUser(session.user) : null;
      }

      // Older API builds without /auth/session.
      const response = await fetchSession("/api/v1/auth/me");
      if (response.status === 401) {
        return null;
      }
      if (!response.ok) {
        throw await parseErrorResponse(response, "Current user session");
      }
      return normalizeUser((await response.json()) as Partial<AuthenticatedUser>);
    },

    async logout(signal) {
      await requestVoid(
        fetchImpl,
        `${baseUrl}/api/v1/auth/logout`,
        "POST",
        signal,
        "Sign out",
      );
    },

    getGitHubLoginUrl() {
      return `${baseUrl}/api/v1/auth/github/login`;
    },

    async createTask(payload, signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Create task",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected create task response format.");
    },

    async listTasks(params, signal) {
      const searchParams = new URLSearchParams({
        page: String(params?.page ?? 1),
        per_page: String(params?.perPage ?? 20),
      });
      if (params?.state) {
        searchParams.set("state", params.state);
      }
      if (params?.repository_full_name) {
        searchParams.set("repository_full_name", params.repository_full_name);
      }
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks?${searchParams.toString()}`,
        { method: "GET", signal },
        "Tasks",
      );
      return parseWith(normalizeTaskList, data, "Unexpected task list response format.");
    },

    async getTask(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}`,
        { method: "GET", signal },
        "Task detail",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected task detail response format.");
    },

    async startWorkflow(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/workflow`,
        { method: "POST", signal },
        "Start contribution workflow",
      );
      return parseWith(normalizeWorkflowDetail, data, "Unexpected workflow start response format.");
    },

    async getWorkflow(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/workflow`,
        { method: "GET", signal },
        "Contribution workflow",
      );
      return parseWith(normalizeWorkflowDetail, data, "Unexpected workflow response format.");
    },

    async pauseWorkflow(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/workflow/pause`,
        { method: "POST", signal },
        "Pause contribution workflow",
      );
      return parseWith(normalizeWorkflowDetail, data, "Unexpected workflow pause response format.");
    },

    async resumeWorkflow(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/workflow/resume`,
        { method: "POST", signal },
        "Resume contribution workflow",
      );
      return parseWith(normalizeWorkflowDetail, data, "Unexpected workflow resume response format.");
    },

    async retryWorkflow(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/workflow/retry`,
        { method: "POST", signal },
        "Retry contribution workflow",
      );
      return parseWith(normalizeWorkflowDetail, data, "Unexpected workflow retry response format.");
    },

    async retryFailedWorkflowStage(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/workflow/retry-stage`,
        { method: "POST", signal },
        "Retry failed contribution stage",
      );
      return parseWith(normalizeWorkflowDetail, data, "Unexpected failed-stage retry response format.");
    },

    async planTask(taskId, payload, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/plan`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload ?? {}),
          signal,
        },
        "Generate task plan",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected task plan response format.");
    },

    async cancelTask(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/cancel`,
        { method: "POST", signal },
        "Cancel task",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected cancel task response format.");
    },

    async executeTask(taskId, agent, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/execute`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(agent ? { agent } : {}),
          signal,
        },
        "Execute coding task",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected task execution response format.");
    },

    async validateTask(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/validate`,
        { method: "POST", signal },
        "Validate task patch",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected validation response format.");
    },

    async retryTask(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/retry`,
        { method: "POST", signal },
        "Retry task",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected retry task response format.");
    },

    async deleteTask(taskId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      await requestVoid(fetchImpl, `${baseUrl}/api/v1/tasks/${id}`, "DELETE", signal, "Delete task");
    },

    async approveTask(taskId, payload, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/approve`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Approve task patch",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected approval response format.");
    },

    async rejectTask(taskId, comment, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/reject`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ comment }),
          signal,
        },
        "Reject task",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected reject response format.");
    },

    async reviseTask(taskId, comment, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/revise`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ comment }),
          signal,
        },
        "Request revision",
      );
      return parseWith(normalizeTaskDetail, data, "Unexpected revision response format.");
    },

    async createPullRequest(taskId, payload, signal) {
      const id = encodeURIComponent(requireNonEmptyId(taskId, "Task ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/tasks/${id}/pull-request`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Create draft pull request",
      );
      return data as ContributionPullRequest;
    },

    async syncPullRequest(prId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(prId, "Pull Request ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/pull-requests/${id}/sync`,
        { method: "POST", signal },
        "Sync PR status",
      );
      return data as ContributionPullRequest;
    },

    async getPreferences(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/preferences`,
        { method: "GET", signal },
        "Preferences",
      );
      return data as UserPreferences;
    },

    async updatePreferences(payload, signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/preferences`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Update preferences",
      );
      return data as UserPreferences;
    },

    async listJobs(params, signal) {
      const sp = new URLSearchParams({
        page: String(params?.page ?? 1),
        per_page: String(params?.perPage ?? 20),
      });
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/jobs?${sp.toString()}`,
        { method: "GET", signal },
        "Background jobs",
      );
      return data as BackgroundJobListResponse;
    },

    async activateAutonomousWorkflow(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/jobs/activate`,
        { method: "POST", signal },
        "Activate autonomous discovery",
      );
      return data as BackgroundJob;
    },

    async enqueueJob(payload, signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/jobs`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          signal,
        },
        "Enqueue job",
      );
      return data as BackgroundJob;
    },

    async runNextJob(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/jobs/run-next`,
        { method: "POST", signal },
        "Run queued job",
      );
      return (data as BackgroundJob | null) ?? null;
    },

    async cancelJob(jobId, signal) {
      const id = encodeURIComponent(requireNonEmptyId(jobId, "Job ID"));
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/jobs/${id}/cancel`,
        { method: "POST", signal },
        "Cancel job",
      );
      return data as BackgroundJob;
    },

    async getMetrics(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/metrics`,
        { method: "GET", signal },
        "Contribution metrics",
      );
      return data as MetricsSummary;
    },

    async getSandboxQuota(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/sandbox/quota`,
        { method: "GET", signal },
        "Sandbox quota",
      );
      return data as SandboxQuotaSummary;
    },

    async getAIExecutionStatus(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/api/v1/ai/providers/status`,
        { method: "GET", signal },
        "AI execution status",
      );
      if (
        !data ||
        typeof data !== "object" ||
        !("execution_mode" in data) ||
        !["FREE_MODE", "AI_MODE"].includes(String((data as { execution_mode?: unknown }).execution_mode)) ||
        typeof (data as { enabled?: unknown }).enabled !== "boolean"
      ) {
        throw new ApiClientError("API returned an unexpected AI execution status response.");
      }
      const status = data as AIExecutionStatus;
      return { execution_mode: status.execution_mode, enabled: status.enabled };
    },

    async getReadiness(signal) {
      const data = await requestJson(
        fetchImpl,
        `${baseUrl}/ready`,
        { method: "GET", signal },
        "Service readiness",
        [503],
      );
      return data as ReadinessSummary;
    },
  };
}

function requireNonEmptyId(raw: string, label: string): string {
  const trimmed = raw.trim();
  if (!trimmed) {
    throw new ApiClientError(`${label} is required.`);
  }
  return trimmed;
}

function parseWith<T>(parser: (raw: unknown) => T, data: unknown, fallbackError: string): T {
  try {
    return parser(data);
  } catch (err) {
    throw new ApiClientError(err instanceof Error ? err.message : fallbackError);
  }
}
