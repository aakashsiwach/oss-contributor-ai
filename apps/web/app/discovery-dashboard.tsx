"use client";

import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import ContextWorkspace from "./components/context-workspace";
import AutonomousDiscoveryPanel from "./components/autonomous-discovery-panel";
import OperationsPanel from "./components/operations-panel";
import ActivityCenter from "./components/activity-center";
import OpportunityCard from "./components/opportunity-card";
import SavedOpportunitiesPanel from "./components/saved-opportunities-panel";
import TaskWorkspace from "./components/task-workspace";
import ToastRegion, { type ToastItem } from "./components/toast-region";
import { type ApiClient, ApiClientError, createApiClient } from "./lib/api-client";
import type { GitHubAuthState } from "./lib/auth";
import type { QualificationReport, RepoContextBundle } from "./lib/intelligence";
import type {
  BackgroundJob,
  ContributionTask,
  MetricsSummary,
  ReadinessSummary,
  SandboxQuotaSummary,
  TaskDetail,
  WorkflowDetail,
  UserPreferences,
  UserPreferenceUpdatePayload,
} from "./lib/tasks";
import { TERMINAL_TASK_STATES } from "./lib/tasks";
import { isTaskActive } from "./lib/run-status";
import { panelId, resolveWorkspaceTab, tabId } from "./lib/workspace-tabs";
import {
  buildStructuredSearchSpec,
  collectRequestedLabels,
  composeDiscoveryQuery,
  computeMaxPage,
  countActiveFilters,
  DEFAULT_DISCOVERY_FILTERS,
  DEFAULT_QUERY_BY_MODE,
  type DiscoveryFilters,
  EXAMPLE_QUERIES,
  extractRepoFullName,
  hasActiveFilters,
  type Issue,
  ISSUE_LABEL_OPTIONS,
  type IssueSort,
  LANGUAGE_OPTIONS,
  MAX_ISSUE_LABELS,
  MIN_STARS_OPTIONS,
  type Repository,
  type RepositorySort,
  sanitizeLabelFilter,
  type SearchMode,
  SORT_OPTIONS_BY_MODE,
  type SortField,
  type SortOrder,
} from "./lib/discovery";
import {
  type CreateOpportunityRequest,
  findSavedOpportunityMatch,
  getOpportunityKey,
  issueToOpportunityRequest,
  type OpportunityFilter,
  repositoryToOpportunityRequest,
  type SavedOpportunity,
} from "./lib/opportunities";

const DISCOVER_MODE_STORAGE_KEY = "oss-contributor-ai:discover-mode";

const SUCCESS_TOAST_TIMEOUT_MS = 5000;

export type DiscoveryDashboardProps = {
  apiClientOverride?: ApiClient;
  authState?: GitHubAuthState;
  loginUrl?: string;
  authEpoch?: number;
  authErrorMessage?: string | null;
  onDismissAuthError?: () => void;
  onUnauthorized?: () => void;
  onNavigateSection?: (section: string) => void;
  activeSection?: string;
};

export default function DiscoveryDashboard(props: DiscoveryDashboardProps) {
  const {
    apiClientOverride,
    authState,
    loginUrl,
    authEpoch = 0,
    authErrorMessage,
    onDismissAuthError,
    onUnauthorized,
    onNavigateSection,
    activeSection = "#discover",
  } = props;
  const apiClient = useMemo(
    () => apiClientOverride ?? createApiClient(),
    [apiClientOverride],
  );
  const effectiveLoginUrl = loginUrl ?? apiClient.getGitHubLoginUrl();

  const [mode, setMode] = useState<SearchMode>("issues");
  const [query, setQuery] = useState<string>(DEFAULT_QUERY_BY_MODE.issues);
  const [filters, setFilters] = useState<DiscoveryFilters>(DEFAULT_DISCOVERY_FILTERS);
  const [perPage, setPerPage] = useState<number>(10);
  const [page, setPage] = useState<number>(1);
  const [sort, setSort] = useState<SortField>("updated");
  const [order, setOrder] = useState<SortOrder>("desc");

  const [repositories, setRepositories] = useState<Repository[]>([]);
  const [issues, setIssues] = useState<Issue[]>([]);
  const [total, setTotal] = useState<number>(0);
  const [incompleteResults, setIncompleteResults] = useState<boolean>(false);
  const [hasSearched, setHasSearched] = useState<boolean>(false);
  const [lastSearchedQuery, setLastSearchedQuery] = useState<string>("");
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string>("");
  const [isRateLimited, setIsRateLimited] = useState<boolean>(false);
  const [retryCountdownSeconds, setRetryCountdownSeconds] = useState<number>(0);

  const [savedItems, setSavedItems] = useState<SavedOpportunity[]>([]);
  const [savedTotal, setSavedTotal] = useState<number>(0);
  const [savedPage, setSavedPage] = useState<number>(1);
  const [savedLoading, setSavedLoading] = useState<boolean>(true);
  const [savedLoadingMore, setSavedLoadingMore] = useState<boolean>(false);
  const [savedHydrated, setSavedHydrated] = useState<boolean>(false);
  const [savedError, setSavedError] = useState<string>("");
  const [savedFilter, setSavedFilter] = useState<OpportunityFilter>("all");
  const [pendingKeys, setPendingKeys] = useState<Set<string>>(() => new Set());
  const [confirmingKey, setConfirmingKey] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const [qualifyingKeys, setQualifyingKeys] = useState<Set<string>>(() => new Set());
  const [qualifications, setQualifications] = useState<Map<string, QualificationReport>>(
    () => new Map(),
  );
  const [qualificationErrors, setQualificationErrors] = useState<Map<string, string>>(
    () => new Map(),
  );

  const [contexts, setContexts] = useState<RepoContextBundle[]>([]);
  const [activeContext, setActiveContext] = useState<RepoContextBundle | null>(null);
  const [contextsLoading, setContextsLoading] = useState<boolean>(false);
  const [inspectingKey, setInspectingKey] = useState<string | null>(null);
  const [deletingContextId, setDeletingContextId] = useState<string | null>(null);
  const [contextError, setContextError] = useState<string>("");

  const [tasks, setTasks] = useState<ContributionTask[]>([]);
  const [activeTask, setActiveTask] = useState<TaskDetail | null>(null);
  const [activeWorkflow, setActiveWorkflow] = useState<WorkflowDetail | null>(null);
  const [workflowBusy, setWorkflowBusy] = useState<boolean>(false);
  const [tasksLoading, setTasksLoading] = useState<boolean>(false);
  const [creatingTask, setCreatingTask] = useState<boolean>(false);
  const [planningTaskId, setPlanningTaskId] = useState<string | null>(null);
  const [executingTaskId, setExecutingTaskId] = useState<string | null>(null);
  const [validatingTaskId, setValidatingTaskId] = useState<string | null>(null);
  const [reviewingTaskId, setReviewingTaskId] = useState<string | null>(null);
  const [creatingPrTaskId, setCreatingPrTaskId] = useState<string | null>(null);
  const [syncingPrId, setSyncingPrId] = useState<string | null>(null);
  const [deletingTaskId, setDeletingTaskId] = useState<string | null>(null);
  const [retryingTaskId, setRetryingTaskId] = useState<string | null>(null);
  const [cancellingTaskId, setCancellingTaskId] = useState<string | null>(null);
  const [taskError, setTaskError] = useState<string>("");
  const [taskSyncError, setTaskSyncError] = useState<string | null>(null);

  const [metrics, setMetrics] = useState<MetricsSummary | null>(null);
  const [sandboxQuota, setSandboxQuota] = useState<SandboxQuotaSummary | null>(null);
  const [readiness, setReadiness] = useState<ReadinessSummary | null>(null);
  const [preferences, setPreferences] = useState<UserPreferences | null>(null);
  const [jobs, setJobs] = useState<BackgroundJob[]>([]);
  const [opsLoading, setOpsLoading] = useState<boolean>(false);
  const [lastBackendSyncAt, setLastBackendSyncAt] = useState<string | null>(null);
  const [lastBackendSyncError, setLastBackendSyncError] = useState<string | null>(null);
  const [savingPrefs, setSavingPrefs] = useState<boolean>(false);
  const [runningJob, setRunningJob] = useState<boolean>(false);

  const searchAbortRef = useRef<AbortController | null>(null);
  const savedAbortRef = useRef<AbortController | null>(null);
  const contextsAbortRef = useRef<AbortController | null>(null);
  const tasksAbortRef = useRef<AbortController | null>(null);
  const opsAbortRef = useRef<AbortController | null>(null);
  const activeTaskIdRef = useRef<string | null>(null);
  const selectionSeqRef = useRef(0);
  const [discoverMode, setDiscoverMode] = useState<"ai" | "github">("ai");
  useEffect(() => {
    const stored = window.localStorage.getItem(DISCOVER_MODE_STORAGE_KEY);
    if (stored === "ai" || stored === "github") setDiscoverMode(stored);
  }, []);
  const changeDiscoverMode = useCallback((next: "ai" | "github") => {
    setDiscoverMode(next);
    window.localStorage.setItem(DISCOVER_MODE_STORAGE_KEY, next);
  }, []);
  const inspectAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    activeTaskIdRef.current = activeTask?.id ?? null;
    if (activeTask?.id && typeof window !== "undefined") {
      window.localStorage.setItem(
        `oss-contributor-ai:${authState?.user?.login ?? "guest"}:active-task`,
        activeTask.id,
      );
    }
  }, [activeTask]);
  const pendingKeysRef = useRef<Set<string>>(new Set());
  const toastTimersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  const toastCounterRef = useRef<number>(0);
  const queryInputRef = useRef<HTMLInputElement | null>(null);

  const dismissToast = useCallback((id: string) => {
    const timer = toastTimersRef.current.get(id);
    if (timer) {
      clearTimeout(timer);
      toastTimersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const pushToast = useCallback(
    (toast: Omit<ToastItem, "id">) => {
      toastCounterRef.current += 1;
      const id = `toast-${toastCounterRef.current}`;
      setToasts((prev) => [...prev.slice(-2), { ...toast, id }]);

      if (toast.kind === "success") {
        const timer = setTimeout(() => {
          dismissToast(id);
        }, SUCCESS_TOAST_TIMEOUT_MS);
        toastTimersRef.current.set(id, timer);
      }
    },
    [dismissToast],
  );

  const loadSavedOpportunities = useCallback(
    async (options?: { appendPage?: number }) => {
      const targetPage = options?.appendPage ?? 1;
      const isAppend = targetPage > 1;

      savedAbortRef.current?.abort();
      const controller = new AbortController();
      savedAbortRef.current = controller;

      if (isAppend) {
        setSavedLoadingMore(true);
      } else {
        setSavedLoading(true);
        setConfirmingKey(null);
      }
      setSavedError("");

      try {
        const response = await apiClient.listOpportunities(
          { page: targetPage, perPage: 100 },
          controller.signal,
        );
        if (controller.signal.aborted) {
          return;
        }
        setSavedTotal(response.total_count);
        setSavedPage(response.page);
        setSavedItems((prev) => {
          if (!isAppend) {
            return response.items;
          }
          const seenIds = new Set(prev.map((item) => item.id));
          return [
            ...prev,
            ...response.items.filter((item) => !seenIds.has(item.id)),
          ];
        });
        setSavedHydrated(true);
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") {
          return;
        }
        if (err instanceof ApiClientError && err.isUnauthorized) {
          onUnauthorized?.();
          setSavedItems([]);
          setSavedTotal(0);
          setSavedHydrated(true);
          setSavedError("Sign in with GitHub to view and manage your saved opportunities.");
          return;
        }
        setSavedError(
          err instanceof Error ? err.message : "Unable to load saved opportunities.",
        );
      } finally {
        if (savedAbortRef.current === controller) {
          setSavedLoading(false);
          setSavedLoadingMore(false);
        }
      }
    },
    [apiClient, onUnauthorized],
  );

  const loadContexts = useCallback(async () => {
    contextsAbortRef.current?.abort();
    const controller = new AbortController();
    contextsAbortRef.current = controller;
    setContextsLoading(true);
    setContextError("");
    try {
      const response = await apiClient.listContexts({ page: 1, perPage: 20 }, controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setContexts(response.items);
      setActiveContext((prev) => {
        if (prev && response.items.some((item) => item.id === prev.id)) {
          return prev;
        }
        return response.items[0] ?? null;
      });
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        return;
      }
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
        setContexts([]);
        setActiveContext(null);
        setContextError("Sign in with GitHub to view or create repository inspection contexts.");
        return;
      }
      if (err instanceof ApiClientError && err.isNotFound) {
        return;
      }
      setContextError(err instanceof Error ? err.message : "Unable to load repository contexts.");
    } finally {
      if (contextsAbortRef.current === controller) {
        setContextsLoading(false);
      }
    }
  }, [apiClient, onUnauthorized]);

  const loadWorkflow = useCallback(async (taskId: string) => {
    try {
      const workflow = await apiClient.getWorkflow(taskId);
      setActiveWorkflow(workflow);
      return workflow;
    } catch (err) {
      if (err instanceof ApiClientError && err.isNotFound) {
        setActiveWorkflow(null);
        return null;
      }
      throw err;
    }
  }, [apiClient]);

  const loadTasks = useCallback(async () => {
    tasksAbortRef.current?.abort();
    const controller = new AbortController();
    tasksAbortRef.current = controller;
    setTasksLoading(true);
    setTaskError("");
    try {
      const response = await apiClient.listTasks({ page: 1, perPage: 20 }, controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setTasks(response.items);
      if (response.items.length > 0) {
        const currentId = activeTaskIdRef.current ??
          (typeof window !== "undefined"
            ? window.localStorage.getItem(
                `oss-contributor-ai:${authState?.user?.login ?? "guest"}:active-task`,
              )
            : null);
        const targetId = currentId && response.items.some((t) => t.id === currentId)
          ? currentId
          : response.items[0].id;
        activeTaskIdRef.current = targetId;
        const sequence = selectionSeqRef.current;
        const [detail, workflow] = await Promise.all([
          apiClient.getTask(targetId, controller.signal),
          apiClient.getWorkflow(targetId, controller.signal).catch((error) => {
            if (error instanceof ApiClientError && error.isNotFound) return null;
            // Keep the last known workflow for this task rather than claiming it has none.
            return undefined;
          }),
        ]);
        if (!controller.signal.aborted && sequence === selectionSeqRef.current) {
          setActiveTask(detail);
          setActiveWorkflow((previous) =>
            workflow !== undefined ? workflow : previous?.task_id === targetId ? previous : null,
          );
        }
      } else {
        setActiveTask(null);
        setActiveWorkflow(null);
      }
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        return;
      }
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
        setTasks([]);
        setActiveTask(null);
        setTaskError("Sign in with GitHub to view and plan Stage 4 contribution tasks.");
        return;
      }
      if (err instanceof ApiClientError && err.isNotFound) {
        return;
      }
      setTaskError(err instanceof Error ? err.message : "Unable to load contribution tasks.");
    } finally {
      if (tasksAbortRef.current === controller) {
        setTasksLoading(false);
      }
    }
  }, [apiClient, onUnauthorized]);

  const loadOperations = useCallback(async (silent = false) => {
    opsAbortRef.current?.abort();
    const controller = new AbortController();
    opsAbortRef.current = controller;
    setOpsLoading(!silent);
    try {
      const [metricsRes, prefsRes, jobsRes, quotaRes, readyRes] = await Promise.allSettled([
        apiClient.getMetrics(controller.signal),
        apiClient.getPreferences(controller.signal),
        apiClient.listJobs({ page: 1, perPage: 20 }, controller.signal),
        apiClient.getSandboxQuota(controller.signal),
        apiClient.getReadiness(controller.signal),
      ]);
      if (controller.signal.aborted) return;

      const sources = [
        ["metrics", metricsRes],
        ["preferences", prefsRes],
        ["background jobs", jobsRes],
        ["sandbox quota", quotaRes],
        ["runtime readiness", readyRes],
      ] as const;
      let successfulSources = 0;
      const failedSources: string[] = [];

      if (metricsRes.status === "fulfilled") {
        setMetrics(metricsRes.value);
        successfulSources += 1;
      } else failedSources.push(sources[0][0]);

      if (prefsRes.status === "fulfilled") {
        setPreferences((current) =>
          current && JSON.stringify(current) === JSON.stringify(prefsRes.value)
            ? current
            : prefsRes.value,
        );
        successfulSources += 1;
      } else failedSources.push(sources[1][0]);

      if (jobsRes.status === "fulfilled") {
        setJobs(jobsRes.value.items);
        successfulSources += 1;
      } else failedSources.push(sources[2][0]);

      if (quotaRes.status === "fulfilled") {
        setSandboxQuota(quotaRes.value);
        successfulSources += 1;
      } else failedSources.push(sources[3][0]);

      if (readyRes.status === "fulfilled") {
        setReadiness(readyRes.value);
        successfulSources += 1;
      } else failedSources.push(sources[4][0]);

      if (successfulSources > 0) {
        setLastBackendSyncAt(new Date().toISOString());
      }
      setLastBackendSyncError(
        failedSources.length > 0
          ? successfulSources > 0
            ? `Partial backend sync. Could not refresh: ${failedSources.join(", ")}. Showing last known values for those sections.`
            : "Backend sync failed. Showing the last known dashboard values; retry the refresh."
          : null,
      );
    } finally {
      if (opsAbortRef.current === controller) {
        setOpsLoading(false);
      }
    }
  }, [apiClient]);

  useEffect(() => {
    void loadSavedOpportunities();
    void loadContexts();
    void loadTasks();
    void loadOperations();
    const timers = toastTimersRef.current;
    return () => {
      searchAbortRef.current?.abort();
      savedAbortRef.current?.abort();
      contextsAbortRef.current?.abort();
      tasksAbortRef.current?.abort();
      opsAbortRef.current?.abort();
      inspectAbortRef.current?.abort();
      for (const timer of timers.values()) {
        clearTimeout(timer);
      }
      timers.clear();
    };
  }, [loadSavedOpportunities, loadContexts, loadTasks, loadOperations, authEpoch]);

  const hasActiveJobs = jobs.some((job) => job.status === "queued" || job.status === "running");

  // Reconcile every live dashboard surface with the backend.
  // Active workflows refresh quickly; idle workspaces back off; hidden tabs pause.
  useEffect(() => {
    let cancelled = false;
    let inFlight = false;
    const active = hasActiveJobs || Boolean(activeWorkflow && ["queued", "running"].includes(activeWorkflow.status)) ||
      Boolean(activeTask && !TERMINAL_TASK_STATES.has(activeTask.state));
    const refreshFromBackend = async () => {
      if (cancelled || inFlight || document.visibilityState !== "visible") return;
      inFlight = true;
      try {
        const [taskList, queueTick] = await Promise.allSettled([
          apiClient.listTasks({ page: 1, perPage: 20 }),
          apiClient.runNextJob(),
          loadOperations(true),
        ]).then((results) => [results[0], results[1]] as const);
        if (cancelled) return;

        let queueProcessingError: string | null = null;
        if (queueTick.status === "fulfilled" && queueTick.value) {
          setJobs((previous) => [
            queueTick.value!,
            ...previous.filter((job) => job.id !== queueTick.value!.id),
          ]);
          // A completed discovery job may have queued the next handoff stage.
          void loadOperations(true);
        } else if (queueTick.status === "rejected" &&
          !(queueTick.reason instanceof Error && queueTick.reason.name === "AbortError")) {
          queueProcessingError = queueTick.reason instanceof Error
            ? `Automatic queue processing is unavailable: ${queueTick.reason.message}`
            : "Automatic queue processing is unavailable.";
        }

        if (taskList.status === "fulfilled") {
          setTasks(taskList.value.items);
          setTaskSyncError(null);
          const selectedId = activeTaskIdRef.current ?? taskList.value.items[0]?.id ?? null;
          if (selectedId && !activeTaskIdRef.current) activeTaskIdRef.current = selectedId;
          if (selectedId && taskList.value.items.some((task) => task.id === selectedId)) {
            const sequence = selectionSeqRef.current;
            try {
              const [detail, workflow] = await Promise.all([
                apiClient.getTask(selectedId),
                apiClient.getWorkflow(selectedId).catch((error) => {
                  if (error instanceof ApiClientError && error.isNotFound) return null;
                  throw error;
                }),
              ]);
              // Skip if the user selected another run while this refresh was in flight.
              if (cancelled || sequence !== selectionSeqRef.current || activeTaskIdRef.current !== selectedId) return;
              setActiveTask(detail);
              setActiveWorkflow(workflow);
            } catch (error) {
              if (cancelled || (error instanceof Error && error.name === "AbortError")) return;
              setTaskSyncError(error instanceof Error ? error.message : "Unable to refresh the selected contribution workflow.");
            }
          } else if (selectedId) {
            setActiveTask(null);
            setActiveWorkflow(null);
          }
        } else if (!(taskList.reason instanceof Error && taskList.reason.name === "AbortError")) {
          setTaskSyncError(taskList.reason instanceof Error
            ? `Unable to refresh contribution task statuses: ${taskList.reason.message}`
            : "Unable to refresh contribution task statuses.");
        }
        if (queueProcessingError) setTaskSyncError(queueProcessingError);
      } finally {
        inFlight = false;
      }
    };
    const interval = window.setInterval(() => void refreshFromBackend(), active ? 5000 : 30000);
    const onVisibility = () => {
      if (document.visibilityState === "visible") void refreshFromBackend();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [apiClient, loadOperations, hasActiveJobs, activeWorkflow?.id, activeWorkflow?.status, activeTask?.id, activeTask?.state]);

  useEffect(() => {
    if (retryCountdownSeconds <= 0) {
      return;
    }
    const timer = setInterval(() => {
      setRetryCountdownSeconds((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [retryCountdownSeconds]);

  async function executeSearch(overrides?: {
    mode?: SearchMode;
    query?: string;
    filters?: DiscoveryFilters;
    page?: number;
    perPage?: number;
    sort?: SortField;
    order?: SortOrder;
  }) {
    const targetMode = overrides?.mode ?? mode;
    const rawQuery = overrides?.query ?? query;
    const targetFilters = overrides?.filters ?? filters;
    const targetPage = overrides?.page ?? page;
    const targetPerPage = overrides?.perPage ?? perPage;
    const targetSort = overrides?.sort ?? sort;
    const targetOrder = overrides?.order ?? order;

    const built = buildStructuredSearchSpec(rawQuery, targetMode, targetFilters);
    if (!built.valid) {
      setError(built.error);
      setIsRateLimited(false);
      setRetryCountdownSeconds(0);
      return;
    }

    searchAbortRef.current?.abort();
    const controller = new AbortController();
    searchAbortRef.current = controller;

    setLoading(true);
    setError("");
    setIsRateLimited(false);
    setRetryCountdownSeconds(0);
    setHasSearched(true);
    setLastSearchedQuery(
      composeDiscoveryQuery(rawQuery, targetMode, targetFilters) || built.spec.query,
    );

    try {
      const requestParams = {
        ...built.spec,
        page: targetPage,
        perPage: targetPerPage,
        sort: targetSort,
        order: targetOrder,
      };

      const result =
        targetMode === "repositories"
          ? await apiClient.searchRepositories(requestParams, controller.signal)
          : await apiClient.searchIssues(requestParams, controller.signal);

      if (controller.signal.aborted) {
        return;
      }

      setTotal(result.total_count ?? 0);
      setIncompleteResults(Boolean(result.incomplete_results));
      setPage(result.page ?? targetPage);
      if (targetMode === "repositories") {
        setRepositories(result.items as Repository[]);
        setIssues([]);
      } else {
        setIssues(result.items as Issue[]);
        setRepositories([]);
      }
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        return;
      }
      setRepositories([]);
      setIssues([]);
      setTotal(0);
      setIncompleteResults(false);
      const rateLimited = err instanceof ApiClientError && err.isRateLimit;
      setIsRateLimited(rateLimited);
      setRetryCountdownSeconds(
        rateLimited && err instanceof ApiClientError && err.retryAfterSeconds
          ? err.retryAfterSeconds
          : 0,
      );
      setError(err instanceof Error ? err.message : "Unable to reach the API.");
    } finally {
      if (searchAbortRef.current === controller) {
        setLoading(false);
      }
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPage(1);
    void executeSearch({ page: 1 });
  }

  function handleModeChange(nextMode: SearchMode) {
    if (nextMode === mode) {
      return;
    }
    searchAbortRef.current?.abort();
    const isUsingDefault =
      query.trim() === "" || query.trim() === DEFAULT_QUERY_BY_MODE[mode];
    const nextQuery = isUsingDefault ? DEFAULT_QUERY_BY_MODE[nextMode] : query;
    const nextFilters: DiscoveryFilters = {
      ...DEFAULT_DISCOVERY_FILTERS,
      language: filters.language,
    };

    setMode(nextMode);
    setQuery(nextQuery);
    setFilters(nextFilters);
    setSort("updated");
    setOrder("desc");
    setPage(1);
    setRepositories([]);
    setIssues([]);
    setTotal(0);
    setIncompleteResults(false);
    setHasSearched(false);
    setLoading(false);
    setError("");
    setIsRateLimited(false);
    setRetryCountdownSeconds(0);
  }

  function handleExampleClick(example: (typeof EXAMPLE_QUERIES)[number]) {
    const resetFilters = { ...DEFAULT_DISCOVERY_FILTERS };
    setMode(example.mode);
    setQuery(example.query);
    setFilters(resetFilters);
    setSort("updated");
    setOrder("desc");
    setPage(1);
    void executeSearch({
      mode: example.mode,
      query: example.query,
      filters: resetFilters,
      sort: "updated",
      order: "desc",
      page: 1,
    });
  }

  function handleBrowseStarter(targetMode: SearchMode) {
    const starterQuery =
      targetMode === "issues"
        ? DEFAULT_QUERY_BY_MODE.issues
        : DEFAULT_QUERY_BY_MODE.repositories;
    const resetFilters = { ...DEFAULT_DISCOVERY_FILTERS };
    setMode(targetMode);
    setQuery(starterQuery);
    setFilters(resetFilters);
    setSort("updated");
    setOrder("desc");
    setPage(1);
    queryInputRef.current?.focus();
    void executeSearch({
      mode: targetMode,
      query: starterQuery,
      filters: resetFilters,
      sort: "updated",
      order: "desc",
      page: 1,
    });
  }

  function updateFilters(nextFilters: DiscoveryFilters, triggerSearch = hasSearched) {
    setFilters(nextFilters);
    setPage(1);
    if (triggerSearch) {
      void executeSearch({ filters: nextFilters, page: 1 });
    }
  }

  function handleToggleIssueLabel(labelValue: string) {
    const exists = filters.labels.some(
      (label) => label.toLowerCase() === labelValue.toLowerCase(),
    );
    if (!exists && collectRequestedLabels(filters).length >= MAX_ISSUE_LABELS) {
      pushToast({
        kind: "error",
        message: `You can filter by up to ${MAX_ISSUE_LABELS} labels at once.`,
      });
      return;
    }
    const nextLabels = exists
      ? filters.labels.filter(
          (label) => label.toLowerCase() !== labelValue.toLowerCase(),
        )
      : [...filters.labels, labelValue];
    updateFilters({ ...filters, labels: nextLabels });
  }

  function handleApplyCustomLabel() {
    const cleaned = sanitizeLabelFilter(filters.customLabel);
    if (!cleaned) {
      if (hasSearched) {
        void executeSearch({ page: 1 });
      }
      return;
    }
    const alreadySelected = filters.labels.some(
      (label) => label.toLowerCase() === cleaned.toLowerCase(),
    );
    if (alreadySelected) {
      updateFilters({ ...filters, customLabel: "" }, hasSearched);
      return;
    }
    if (filters.labels.length >= MAX_ISSUE_LABELS) {
      pushToast({
        kind: "error",
        message: `You can filter by up to ${MAX_ISSUE_LABELS} labels at once.`,
      });
      return;
    }
    updateFilters(
      {
        ...filters,
        labels: [...filters.labels, cleaned],
        customLabel: "",
      },
      true,
    );
  }

  function handleResetFilters() {
    const resetFilters = { ...DEFAULT_DISCOVERY_FILTERS };
    setFilters(resetFilters);
    setPage(1);
    if (hasSearched) {
      void executeSearch({ filters: resetFilters, page: 1 });
    }
  }

  function handleSortChange(nextSort: SortField) {
    setSort(nextSort);
    setPage(1);
    if (hasSearched) {
      void executeSearch({ sort: nextSort, page: 1 });
    }
  }

  function handleOrderChange(nextOrder: SortOrder) {
    setOrder(nextOrder);
    setPage(1);
    if (hasSearched) {
      void executeSearch({ order: nextOrder, page: 1 });
    }
  }

  function handlePerPageChange(nextPerPage: number) {
    setPerPage(nextPerPage);
    setPage(1);
    if (hasSearched) {
      void executeSearch({ perPage: nextPerPage, page: 1 });
    }
  }

  function handlePageChange(nextPage: number) {
    setPage(nextPage);
    void executeSearch({ page: nextPage });
  }

  function markKeyPending(key: string, isPending: boolean) {
    const next = new Set(pendingKeysRef.current);
    if (isPending) {
      next.add(key);
    } else {
      next.delete(key);
    }
    pendingKeysRef.current = next;
    setPendingKeys(next);
  }

  async function handleSaveOpportunity(payload: CreateOpportunityRequest) {
    const key = getOpportunityKey(payload.opportunity_type, payload.github_id);
    if (pendingKeysRef.current.has(key)) {
      return;
    }
    const existing = findSavedOpportunityMatch(
      savedItems,
      payload.opportunity_type,
      payload.github_id,
    );
    if (existing) {
      pushToast({
        kind: "error",
        message: `"${payload.title}" is already in your saved opportunities.`,
      });
      return;
    }

    setConfirmingKey(null);
    markKeyPending(key, true);

    try {
      const created = await apiClient.createOpportunity(payload);
      setSavedItems((prev) => {
        if (findSavedOpportunityMatch(prev, created.opportunity_type, created.github_id)) {
          return prev;
        }
        setSavedTotal((prevTotal) => Math.max(prev.length + 1, prevTotal + 1));
        return [created, ...prev];
      });
      setSavedHydrated(true);
      setSavedError("");
      pushToast({
        kind: "success",
        message: `Saved "${created.title}" to your opportunities.`,
      });
    } catch (err) {
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
        pushToast({
          kind: "error",
          message: "Please sign in with GitHub to save opportunities.",
        });
        return;
      }
      if (err instanceof ApiClientError && err.isConflict) {
        await loadSavedOpportunities();
        pushToast({
          kind: "error",
          message: `"${payload.title}" was already saved. Synced your saved list.`,
        });
        return;
      }
      pushToast({
        kind: "error",
        message:
          err instanceof Error
            ? err.message
            : `Failed to save "${payload.title}".`,
        actionLabel: "Retry",
        onAction: () => {
          void handleSaveOpportunity(payload);
        },
      });
    } finally {
      markKeyPending(key, false);
    }
  }

  async function handleRemoveOpportunity(item: SavedOpportunity) {
    const key = getOpportunityKey(item.opportunity_type, item.github_id);
    if (pendingKeysRef.current.has(key)) {
      return;
    }

    markKeyPending(key, true);

    try {
      await apiClient.deleteOpportunity(item.id);
      setConfirmingKey((prev) => (prev === key ? null : prev));
      setSavedItems((prev) => prev.filter((entry) => entry.id !== item.id));
      setSavedTotal((prevTotal) => Math.max(0, prevTotal - 1));
      pushToast({
        kind: "success",
        message: `Removed "${item.title}" from saved opportunities.`,
      });
    } catch (err) {
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
        pushToast({
          kind: "error",
          message: "Please sign in with GitHub to modify saved opportunities.",
        });
        return;
      }
      if (err instanceof ApiClientError && err.status === 404) {
        setConfirmingKey((prev) => (prev === key ? null : prev));
        setSavedItems((prev) => prev.filter((entry) => entry.id !== item.id));
        setSavedTotal((prevTotal) => Math.max(0, prevTotal - 1));
        pushToast({
          kind: "success",
          message: `"${item.title}" was already removed. Synced your saved list.`,
        });
        return;
      }
      pushToast({
        kind: "error",
        message:
          err instanceof Error
            ? err.message
            : `Failed to remove "${item.title}".`,
        actionLabel: "Retry",
        onAction: () => {
          void handleRemoveOpportunity(item);
        },
      });
    } finally {
      markKeyPending(key, false);
    }
  }

  async function handleQualifyTarget(key: string, githubUrl: string) {
    if (qualifyingKeys.has(key)) {
      return;
    }
    setQualifyingKeys((prev) => new Set(prev).add(key));
    setQualificationErrors((prev) => {
      const next = new Map(prev);
      next.delete(key);
      return next;
    });

    try {
      const report = await apiClient.qualifyTarget(githubUrl);
      setQualifications((prev) => new Map(prev).set(key, report));
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Unable to qualify opportunity.";
      setQualificationErrors((prev) => new Map(prev).set(key, msg));
    } finally {
      setQualifyingKeys((prev) => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  }

  async function handleInspectRepository(
    key: string,
    githubUrl: string,
    opportunityId?: string,
    ref?: string,
  ) {
    inspectAbortRef.current?.abort();
    const controller = new AbortController();
    inspectAbortRef.current = controller;

    setInspectingKey(key);
    setContextError("");

    try {
      const bundle = await apiClient.inspectRepository(
        { github_url: githubUrl, opportunity_id: opportunityId ?? null, ref },
        controller.signal,
      );
      if (controller.signal.aborted) {
        return;
      }
      setContexts((prev) => [bundle, ...prev.filter((entry) => entry.id !== bundle.id)]);
      setActiveContext(bundle);
      onNavigateSection?.("#contexts");
      pushToast({
        kind: "success",
        message: `Inspected ${bundle.repository_full_name} @ ${bundle.commit_sha.slice(0, 7)}.`,
      });
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        return;
      }
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
      }
      const msg = err instanceof Error ? err.message : "Repository inspection failed.";
      setContextError(msg);
      pushToast({ kind: "error", message: msg });
    } finally {
      if (inspectAbortRef.current === controller) {
        setInspectingKey(null);
      }
    }
  }

  async function handleDeleteContext(contextId: string) {
    if (deletingContextId === contextId) {
      return;
    }
    setDeletingContextId(contextId);
    try {
      await apiClient.deleteContext(contextId);
      setContexts((prev) => {
        const remaining = prev.filter((item) => item.id !== contextId);
        setActiveContext((current) =>
          current?.id === contextId ? remaining[0] ?? null : current,
        );
        return remaining;
      });
      pushToast({ kind: "success", message: "Removed inspected repository context." });
    } catch (err) {
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
      }
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to remove context.",
      });
    } finally {
      setDeletingContextId(null);
    }
  }

  async function handleSelectTask(taskId: string) {
    setTaskError("");
    // Point the background poller at the new selection immediately, and drop any
    // response that arrives after the user has selected a different run.
    activeTaskIdRef.current = taskId;
    const sequence = ++selectionSeqRef.current;
    try {
      const [detail, workflow] = await Promise.all([
        apiClient.getTask(taskId),
        apiClient.getWorkflow(taskId).catch((error) => {
          if (error instanceof ApiClientError && error.isNotFound) return null;
          throw error;
        }),
      ]);
      if (sequence !== selectionSeqRef.current) return;
      // Commit task and workflow together so no render pairs a task with a stale workflow.
      setActiveTask(detail);
      setActiveWorkflow(workflow);
    } catch (err) {
      if (sequence !== selectionSeqRef.current) return;
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
      }
      setTaskError(err instanceof Error ? err.message : "Failed to load task details.");
    }
  }

  async function handleCreateTask(input: {
    contextId: string;
    opportunityId: string | null;
    title: string;
    taskDescription: string;
    allowedPaths: string[];
    maxTokens: number;
    maxWallSeconds: number;
  }) {
    if (creatingTask) {
      return;
    }
    setCreatingTask(true);
    setTaskError("");
    try {
      const created = await apiClient.createTask({
        context_id: input.contextId,
        opportunity_id: input.opportunityId,
        title: input.title,
        task_description: input.taskDescription,
        allowed_paths: input.allowedPaths,
        budget: {
          max_tokens: input.maxTokens,
          max_wall_seconds: input.maxWallSeconds,
        },
      });
      setTasks((prev) => [created, ...prev.filter((t) => t.id !== created.id)]);
      setActiveTask(created);
      pushToast({ kind: "success", message: `Created bounded task "${created.title}".` });
    } catch (err) {
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
      }
      const msg = err instanceof Error ? err.message : "Failed to create task.";
      setTaskError(msg);
      pushToast({ kind: "error", message: msg });
    } finally {
      setCreatingTask(false);
    }
  }

  async function runTaskMutation(
    taskId: string,
    activeBusyId: string | null,
    setBusyId: (value: string | null) => void,
    operation: () => Promise<TaskDetail>,
    fallbackError: string,
    getToast: (updated: TaskDetail) => { kind: "success" | "error"; message: string },
  ) {
    if (activeBusyId === taskId) {
      return;
    }
    setBusyId(taskId);
    setTaskError("");
    try {
      const updated = await operation();
      setTasks((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
      setActiveTask(updated);
      pushToast(getToast(updated));
    } catch (err) {
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
      } else {
        try {
          const synced = await apiClient.getTask(taskId);
          setTasks((prev) => prev.map((t) => (t.id === synced.id ? synced : t)));
          setActiveTask((prev) => (prev?.id === synced.id ? synced : prev));
        } catch {
          // Best-effort sync; keep primary error toast intact.
        }
      }
      const msg = err instanceof Error ? err.message : fallbackError;
      setTaskError(msg);
      pushToast({ kind: "error", message: msg });
    } finally {
      setBusyId(null);
    }
  }

  async function handleStartWorkflow(taskId: string) {
    if (workflowBusy) return;
    setWorkflowBusy(true);
    setTaskError("");
    try {
      const workflow = await apiClient.startWorkflow(taskId);
      setActiveWorkflow(workflow);
      const detail = await apiClient.getTask(taskId);
      setActiveTask(detail);
      setTasks((prev) => prev.map((task) => task.id === detail.id ? detail : task));
      pushToast({ kind: "success", message: "End-to-end contribution workflow queued." });
      void loadOperations();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not start contribution workflow.";
      setTaskError(msg);
      pushToast({ kind: "error", message: msg });
    } finally {
      setWorkflowBusy(false);
    }
  }

  async function handleRefreshWorkflow(taskId: string) {
    if (workflowBusy) return;
    setWorkflowBusy(true);
    try {
      await loadWorkflow(taskId);
      const detail = await apiClient.getTask(taskId);
      setActiveTask(detail);
      setTasks((prev) => prev.map((task) => task.id === detail.id ? detail : task));
    } catch (err) {
      setTaskError(err instanceof Error ? err.message : "Could not refresh contribution workflow.");
    } finally {
      setWorkflowBusy(false);
    }
  }

  async function handlePauseWorkflow(taskId: string) {
    if (workflowBusy) return;
    setWorkflowBusy(true);
    try {
      setActiveWorkflow(await apiClient.pauseWorkflow(taskId));
    } catch (err) {
      setTaskError(err instanceof Error ? err.message : "Could not pause contribution workflow.");
    } finally {
      setWorkflowBusy(false);
    }
  }

  async function handleRetryWorkflow(taskId: string) {
    if (workflowBusy) return;
    setWorkflowBusy(true);
    try {
      setActiveWorkflow(await apiClient.retryWorkflow(taskId));
      pushToast({ kind: "success", message: "Retry queued from the failed stage; completed stages were kept." });
      void loadOperations();
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Could not retry contribution workflow.";
      setTaskError(msg);
      pushToast({ kind: "error", message: msg });
    } finally {
      setWorkflowBusy(false);
    }
  }

  async function handleResumeWorkflow(taskId: string) {
    if (workflowBusy) return;
    setWorkflowBusy(true);
    try {
      setActiveWorkflow(await apiClient.resumeWorkflow(taskId));
      pushToast({ kind: "success", message: "Contribution workflow resumed." });
    } catch (err) {
      setTaskError(err instanceof Error ? err.message : "Could not resume contribution workflow.");
    } finally {
      setWorkflowBusy(false);
    }
  }

  function handleGeneratePlan(taskId: string) {
    return runTaskMutation(
      taskId,
      planningTaskId,
      setPlanningTaskId,
      () => apiClient.planTask(taskId, {}),
      "Failed to generate AI plan.",
      (updated) => ({
        kind: updated.state === "rejected" ? "error" : "success",
        message: `Task plan generated (state: ${updated.state}).`,
      }),
    );
  }

  function handleExecuteTask(taskId: string) {
    return runTaskMutation(
      taskId,
      executingTaskId,
      setExecutingTaskId,
      () => apiClient.executeTask(taskId),
      "Coding execution failed.",
      (updated) => ({
        kind: "success",
        message: `Sandbox coding run finished (state: ${updated.state}).`,
      }),
    );
  }

  function handleValidateTask(taskId: string) {
    return runTaskMutation(
      taskId,
      validatingTaskId,
      setValidatingTaskId,
      () => apiClient.validateTask(taskId),
      "Sandbox validation failed.",
      (updated) => ({
        kind: updated.validation_results?.overall_status === "passed" ? "success" : "error",
        message: `Sandbox validation finished (${updated.validation_results?.overall_status ?? updated.state}).`,
      }),
    );
  }

  function handleRetryTask(taskId: string) {
    return runTaskMutation(
      taskId,
      retryingTaskId,
      setRetryingTaskId,
      () => apiClient.retryTask(taskId),
      "Retry failed.",
      (updated) => ({
        kind: "success",
        message: `Task queued for retry #${updated.retry_count}.`,
      }),
    );
  }

  function handleCancelTask(taskId: string) {
    return runTaskMutation(
      taskId,
      cancellingTaskId,
      setCancellingTaskId,
      () => apiClient.cancelTask(taskId),
      "Failed to cancel task.",
      (updated) => ({
        kind: "success",
        message: `Cancelled task "${updated.title}".`,
      }),
    );
  }

  function handleApproveTask(
    taskId: string,
    input: {
      patchSha256: string;
      comment: string;
      waiveValidation: boolean;
      waiverReason: string;
    },
  ) {
    return runTaskMutation(
      taskId,
      reviewingTaskId,
      setReviewingTaskId,
      () =>
        apiClient.approveTask(taskId, {
          patch_sha256: input.patchSha256,
          comment: input.comment,
          waive_validation: input.waiveValidation,
          waiver_reason: input.waiverReason || null,
        }),
      "Failed to record patch approval.",
      () => ({
        kind: "success",
        message: "Approved exact patch hash. Ready for explicit draft PR confirmation.",
      }),
    );
  }

  function handleRejectTask(taskId: string, comment: string) {
    return runTaskMutation(
      taskId,
      reviewingTaskId,
      setReviewingTaskId,
      () => apiClient.rejectTask(taskId, comment),
      "Failed to reject patch.",
      () => ({
        kind: "error",
        message: "Patch rejected.",
      }),
    );
  }

  function handleReviseTask(taskId: string, comment: string) {
    return runTaskMutation(
      taskId,
      reviewingTaskId,
      setReviewingTaskId,
      () => apiClient.reviseTask(taskId, comment),
      "Failed to request revision.",
      () => ({
        kind: "success",
        message: "Revision requested; task returned to revision_requested.",
      }),
    );
  }

  async function handleCreatePullRequest(
    taskId: string,
    input: { title: string; body: string; branchName: string },
  ) {
    if (creatingPrTaskId === taskId) {
      return;
    }
    setCreatingPrTaskId(taskId);
    setTaskError("");
    try {
      const pr = await apiClient.createPullRequest(taskId, {
        title: input.title,
        body: input.body,
        branch_name: input.branchName,
      });
      const detail = await apiClient.getTask(taskId);
      setTasks((prev) => prev.map((t) => (t.id === detail.id ? detail : t)));
      setActiveTask(detail);
      void loadOperations();
      pushToast({
        kind: "success",
        message: `Opened draft PR #${pr.pr_number} on GitHub.`,
      });
    } catch (err) {
      if (err instanceof ApiClientError && err.isUnauthorized) {
        onUnauthorized?.();
      }
      const msg = err instanceof Error ? err.message : "Failed to open draft PR.";
      setTaskError(msg);
      pushToast({ kind: "error", message: msg });
    } finally {
      setCreatingPrTaskId(null);
    }
  }

  async function handleSyncPullRequest(prId: string, taskId: string) {
    if (syncingPrId === prId) {
      return;
    }
    setSyncingPrId(prId);
    try {
      const synced = await apiClient.syncPullRequest(prId);
      const detail = await apiClient.getTask(taskId);
      setTasks((prev) => prev.map((t) => (t.id === detail.id ? detail : t)));
      setActiveTask(detail);
      void loadOperations();
      pushToast({
        kind: "success",
        message: `PR #${synced.pr_number} synced (${synced.pr_state}, CI: ${synced.ci_status}).`,
      });
    } catch (err) {
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to sync PR status.",
      });
    } finally {
      setSyncingPrId(null);
    }
  }

  async function handleDeleteTask(taskId: string) {
    if (deletingTaskId === taskId) {
      return;
    }
    setDeletingTaskId(taskId);
    try {
      await apiClient.deleteTask(taskId);
      if (typeof window !== "undefined" && activeTask?.id === taskId) {
        window.localStorage.removeItem(
          `oss-contributor-ai:${authState?.user?.login ?? "guest"}:active-task`,
        );
      }
      setTasks((prev) => {
        const remaining = prev.filter((t) => t.id !== taskId);
        if (activeTask?.id === taskId) {
          setActiveTask(null);
        }
        return remaining;
      });
      void loadOperations();
      pushToast({ kind: "success", message: "Deleted contribution task." });
    } catch (err) {
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to delete task.",
      });
    } finally {
      setDeletingTaskId(null);
    }
  }

  async function handleSavePreferences(payload: UserPreferenceUpdatePayload) {
    setSavingPrefs(true);
    try {
      const updated = await apiClient.updatePreferences(payload);
      setPreferences(updated);
      void loadOperations(true);
      pushToast({ kind: "success", message: "Saved preferences and daily quotas." });
    } catch (err) {
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to save preferences.",
      });
    } finally {
      setSavingPrefs(false);
    }
  }

  async function handleEnqueueJob(jobType: BackgroundJob["job_type"]) {
    try {
      const created = await apiClient.enqueueJob({ job_type: jobType });
      setJobs((prev) => [created, ...prev.filter((j) => j.id !== created.id)]);
      void loadOperations(true);
      pushToast({ kind: "success", message: `Queued ${jobType} job.` });
    } catch (err) {
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to enqueue job.",
      });
    }
  }

  async function handleRunNextJob() {
    if (runningJob) {
      return;
    }
    setRunningJob(true);
    try {
      const ran = await apiClient.runNextJob();
      void loadOperations();
      pushToast({
        kind: "success",
        message: ran ? `Processed job ${ran.job_type} (${ran.status}).` : "No queued jobs to run.",
      });
    } catch (err) {
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to process background job.",
      });
    } finally {
      setRunningJob(false);
    }
  }

  async function handleCancelJob(jobId: string) {
    try {
      const cancelled = await apiClient.cancelJob(jobId);
      setJobs((prev) => prev.map((j) => (j.id === cancelled.id ? cancelled : j)));
      void loadOperations(true);
      pushToast({ kind: "success", message: "Cancelled queued job." });
    } catch (err) {
      pushToast({
        kind: "error",
        message: err instanceof Error ? err.message : "Failed to cancel job.",
      });
    }
  }

  const section = resolveWorkspaceTab(activeSection) ?? "discover";
  const activePipelineCount = tasks.filter(isTaskActive).length;
  const failedPipelineCount = tasks.filter((task) => task.state === "failed").length;
  const reviewPipelineCount = tasks.filter(
    (task) => task.state === "awaiting_review" || task.state === "revision_requested",
  ).length;
  const activeItems = mode === "issues" ? issues : repositories;
  const maxPage = computeMaxPage(total, perPage);
  const sortOptions = SORT_OPTIONS_BY_MODE[mode];
  const filtersActive = hasActiveFilters(filters, mode);
  const activeFilterCount = countActiveFilters(filters, mode);
  const previewQuery = composeDiscoveryQuery(query, mode, filters);
  const isCheckingInitialSaved = savedLoading && !savedHydrated && !savedError;

  return (
    <div className="discovery" data-active-section={activeSection}>
      <ToastRegion toasts={toasts} onDismiss={dismissToast} />

      {authErrorMessage && (
        <div className="auth-banner" role="alert">
          <span>{authErrorMessage}</span>
          <div className="auth-banner-actions">
            <a className="auth-button" href={effectiveLoginUrl}>
              Sign in with GitHub
            </a>
            {onDismissAuthError && (
              <button type="button" className="auth-button" onClick={onDismissAuthError}>
                Dismiss
              </button>
            )}
          </div>
        </div>
      )}

      {!authErrorMessage && authState?.status === "disconnected" && authState.required && (
        <div className="auth-banner" role="status">
          <span>{authState.note}</span>
          <div className="auth-banner-actions">
            <a className="auth-button" href={effectiveLoginUrl}>
              Sign in with GitHub
            </a>
          </div>
        </div>
      )}

      <div
        role="tabpanel"
        id={panelId("activity")}
        aria-labelledby={tabId("activity")}
        hidden={section !== "activity"}
      >
        <ActivityCenter tasks={tasks} jobs={jobs} activeTask={activeTask} workflow={activeWorkflow} syncError={taskSyncError} workflowBusy={workflowBusy} onPauseWorkflow={(id) => void handlePauseWorkflow(id)} onResumeWorkflow={(id) => void handleResumeWorkflow(id)} onRetryWorkflow={(id) => void handleRetryWorkflow(id)} onRetryTask={(id) => void handleRetryTask(id)} onCancelTask={(id) => void handleCancelTask(id)} onApproveTask={(id, input) => void handleApproveTask(id, input)} onRejectTask={(id, comment) => void handleRejectTask(id, comment)} onSelectTask={(id) => void handleSelectTask(id)} onRefresh={() => { void loadTasks(); void loadOperations(); }} currentUserLogin={authState?.user?.login ?? null} />
      </div>

      <div
        role="tabpanel"
        id={panelId("discover")}
        aria-labelledby={tabId("discover")}
        hidden={section !== "discover"}
      >
      <div className="section-heading discover-heading">
        <div>
          <p className="eyebrow">DISCOVER</p>
          <h2 id="discovery-title">Find your next contribution</h2>
          <p>
            {discoverMode === "ai"
              ? "AI-ranked: search open issues, check repository health and competing pull requests, then rank the strongest opportunities. No code runs during discovery."
              : "GitHub search: search public repositories and open issues with structured filters, and save opportunities to revisit later."}
          </p>
        </div>
        <div className="segmented-toggle" role="group" aria-label="Discovery mode">
          <button
            type="button"
            aria-pressed={discoverMode === "ai"}
            className={discoverMode === "ai" ? "active" : undefined}
            onClick={() => changeDiscoverMode("ai")}
          >
            AI-ranked
          </button>
          <button
            type="button"
            aria-pressed={discoverMode === "github"}
            className={discoverMode === "github" ? "active" : undefined}
            onClick={() => changeDiscoverMode("github")}
          >
            GitHub search
          </button>
        </div>
      </div>

      <div className="pipeline-summary-strip" role="status">
        <span><strong>{activePipelineCount}</strong> active pipeline{activePipelineCount === 1 ? "" : "s"}</span>
        <span><strong>{failedPipelineCount}</strong> failed</span>
        <span><strong>{reviewPipelineCount}</strong> awaiting review</span>
        <button type="button" className="link-button" onClick={() => onNavigateSection?.("#activity")}>
          Open activity →
        </button>
      </div>

      <div hidden={discoverMode !== "ai"}>
        <AutonomousDiscoveryPanel embedded onSaved={() => void loadSavedOpportunities()} />
      </div>

      <div hidden={discoverMode !== "github"}>
      <div className="search-panel">
        <div className="tabs" role="tablist" aria-label="Search type">
          <button
            type="button"
            role="tab"
            aria-selected={mode === "issues"}
            className={mode === "issues" ? "tab active" : "tab"}
            onClick={() => handleModeChange("issues")}
          >
            Open issues
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === "repositories"}
            className={mode === "repositories" ? "tab active" : "tab"}
            onClick={() => handleModeChange("repositories")}
          >
            Repositories
          </button>
        </div>

        <form className="search-form" onSubmit={handleSubmit} noValidate>
          <label className="sr-only" htmlFor="discovery-query">
            GitHub search query
          </label>
          <input
            ref={queryInputRef}
            id="discovery-query"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            minLength={2}
            maxLength={200}
            required
            placeholder={
              mode === "issues"
                ? "Try memory leak, type error, documentation..."
                : "Try fastapi, cli, machine learning..."
            }
          />
          <button className="search-button" type="submit" disabled={loading}>
            {loading && <span className="spinner spinner-dark" aria-hidden="true" />}
            <span>{loading ? "Searching…" : "Search GitHub"}</span>
          </button>
        </form>

        <div className="search-controls">
          <div className="control-group">
            <label htmlFor="discovery-language">Language</label>
            <select
              id="discovery-language"
              value={filters.language}
              disabled={loading}
              onChange={(event) =>
                updateFilters({ ...filters, language: event.target.value })
              }
            >
              {LANGUAGE_OPTIONS.map((option) => (
                <option key={option.value || "all"} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          {mode === "repositories" && (
            <>
              <div className="control-group">
                <label htmlFor="discovery-min-stars">Stars</label>
                <select
                  id="discovery-min-stars"
                  value={filters.minStars}
                  disabled={loading}
                  onChange={(event) =>
                    updateFilters({ ...filters, minStars: event.target.value })
                  }
                >
                  {MIN_STARS_OPTIONS.map((option) => (
                    <option key={option.value || "any"} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="control-group">
                <label htmlFor="discovery-topic">Topic</label>
                <input
                  id="discovery-topic"
                  type="text"
                  value={filters.topic}
                  disabled={loading}
                  maxLength={50}
                  placeholder="e.g. fastapi"
                  onChange={(event) =>
                    setFilters((prev) => ({
                      ...prev,
                      topic: event.target.value.toLowerCase(),
                    }))
                  }
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      setPage(1);
                      void executeSearch({ page: 1 });
                    }
                  }}
                />
              </div>
            </>
          )}

          {mode === "issues" && (
            <div className="control-group">
              <label htmlFor="discovery-repo">Repository</label>
              <input
                id="discovery-repo"
                type="text"
                value={filters.repo}
                disabled={loading}
                maxLength={140}
                placeholder="owner/repo"
                onChange={(event) =>
                  setFilters((prev) => ({ ...prev, repo: event.target.value }))
                }
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    setPage(1);
                    void executeSearch({ page: 1 });
                  }
                }}
              />
            </div>
          )}

          <div className="control-group">
            <label htmlFor="discovery-sort">Sort by</label>
            <select
              id="discovery-sort"
              value={sort}
              disabled={loading}
              onChange={(event) =>
                handleSortChange(event.target.value as RepositorySort | IssueSort)
              }
            >
              {sortOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          <div className="control-group">
            <label htmlFor="discovery-order">Order</label>
            <select
              id="discovery-order"
              value={order}
              disabled={loading}
              onChange={(event) => handleOrderChange(event.target.value as SortOrder)}
            >
              <option value="desc">Descending</option>
              <option value="asc">Ascending</option>
            </select>
          </div>

          <div className="control-group">
            <label htmlFor="discovery-per-page">Per page</label>
            <select
              id="discovery-per-page"
              value={perPage}
              disabled={loading}
              onChange={(event) => handlePerPageChange(Number(event.target.value))}
            >
              <option value={10}>10</option>
              <option value={20}>20</option>
              <option value={30}>30</option>
            </select>
          </div>
        </div>

        <div className="filter-bar">
          {mode === "issues" ? (
            <>
              <div className="filter-chips" role="group" aria-label="Issue label filters">
                <span className="filter-label">Labels:</span>
                {ISSUE_LABEL_OPTIONS.map((labelOption) => {
                  const active = filters.labels.some(
                    (selected) =>
                      selected.toLowerCase() === labelOption.value.toLowerCase(),
                  );
                  return (
                    <button
                      key={labelOption.value}
                      type="button"
                      className={active ? "chip active" : "chip"}
                      aria-pressed={active}
                      disabled={loading}
                      onClick={() => handleToggleIssueLabel(labelOption.value)}
                    >
                      {labelOption.label}
                    </button>
                  );
                })}
                {filters.labels
                  .filter(
                    (label) =>
                      !ISSUE_LABEL_OPTIONS.some(
                        (preset) => preset.value.toLowerCase() === label.toLowerCase(),
                      ),
                  )
                  .map((custom) => (
                    <button
                      key={custom}
                      type="button"
                      className="chip active"
                      aria-pressed={true}
                      disabled={loading}
                      onClick={() => handleToggleIssueLabel(custom)}
                      title="Remove custom label filter"
                    >
                      {custom} ×
                    </button>
                  ))}
                <button
                  type="button"
                  className={filters.noAssignee ? "chip active" : "chip"}
                  aria-pressed={filters.noAssignee}
                  disabled={loading}
                  onClick={() =>
                    updateFilters({ ...filters, noAssignee: !filters.noAssignee })
                  }
                >
                  Unclaimed only
                </button>
              </div>

              <div className="control-group custom-label-group">
                <label htmlFor="discovery-custom-label">Custom label</label>
                <input
                  id="discovery-custom-label"
                  type="text"
                  value={filters.customLabel}
                  disabled={loading}
                  maxLength={50}
                  placeholder="e.g. hacktoberfest"
                  onChange={(event) =>
                    setFilters((prev) => ({
                      ...prev,
                      customLabel: sanitizeLabelFilter(event.target.value),
                    }))
                  }
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      handleApplyCustomLabel();
                    }
                  }}
                />
                <button
                  type="button"
                  className="apply-filter-button"
                  disabled={loading || !filters.customLabel.trim()}
                  onClick={handleApplyCustomLabel}
                >
                  Add
                </button>
              </div>
            </>
          ) : (
            <div
              className="filter-chips"
              role="group"
              aria-label="Repository contribution filters"
            >
              <span className="filter-label">Filters:</span>
              <button
                type="button"
                className={filters.excludeArchived ? "chip active" : "chip"}
                aria-pressed={filters.excludeArchived}
                disabled={loading}
                onClick={() =>
                  updateFilters({
                    ...filters,
                    excludeArchived: !filters.excludeArchived,
                  })
                }
              >
                Exclude archived
              </button>
              <button
                type="button"
                className={filters.goodFirstIssuesOnly ? "chip active" : "chip"}
                aria-pressed={filters.goodFirstIssuesOnly}
                disabled={loading}
                onClick={() =>
                  updateFilters({
                    ...filters,
                    goodFirstIssuesOnly: !filters.goodFirstIssuesOnly,
                  })
                }
              >
                Has good first issues
              </button>
              <button
                type="button"
                className={filters.helpWantedOnly ? "chip active" : "chip"}
                aria-pressed={filters.helpWantedOnly}
                disabled={loading}
                onClick={() =>
                  updateFilters({
                    ...filters,
                    helpWantedOnly: !filters.helpWantedOnly,
                  })
                }
              >
                Has help wanted
              </button>
            </div>
          )}

          {filtersActive && (
            <button
              type="button"
              className="reset-filters-button"
              disabled={loading}
              onClick={handleResetFilters}
            >
              Reset filters ({activeFilterCount})
            </button>
          )}
        </div>

        {filtersActive && previewQuery && (
          <p className="query-preview">
            Active search: <code>{previewQuery}</code>
          </p>
        )}

        <p className="hint">
          Examples:{" "}
          {EXAMPLE_QUERIES.map((example, index) => (
            <span key={example.label}>
              {index > 0 ? " · " : ""}
              <button
                type="button"
                disabled={loading}
                onClick={() => handleExampleClick(example)}
              >
                {example.label}
              </button>
            </span>
          ))}
        </p>
      </div>

      {error && (
        <div className="notice error" role="alert">
          <p>
            {error}
            {isRateLimited && retryCountdownSeconds > 0
              ? ` Retry will unlock in ${retryCountdownSeconds}s.`
              : !isRateLimited
                ? " The workspace service may be temporarily unavailable. Try again in a moment."
                : ""}
          </p>
          <button
            type="button"
            className="retry-button"
            onClick={() => void executeSearch()}
            disabled={loading || retryCountdownSeconds > 0}
          >
            {retryCountdownSeconds > 0
              ? `Retry in ${retryCountdownSeconds}s`
              : "Retry search"}
          </button>
        </div>
      )}

      {loading && (
        <div className="results-list" aria-busy="true" aria-live="polite">
          <p className="empty-state">Searching GitHub…</p>
          {[0, 1, 2].map((skeleton) => (
            <div className="result-card skeleton-card" key={skeleton} aria-hidden="true">
              <div className="skeleton-line skeleton-title" />
              <div className="skeleton-line skeleton-body" />
              <div className="skeleton-line skeleton-meta" />
            </div>
          ))}
        </div>
      )}

      {!loading && !error && !hasSearched && (
        <p className="empty-state">
          Run a search, combine filters, or pick an example query above to explore contribution
          opportunities.
        </p>
      )}

      {!loading && !error && hasSearched && activeItems.length === 0 && (
        <div className="empty-panel" role="status">
          <p className="empty-title">
            No matching {mode === "issues" ? "open issues" : "repositories"} found
          </p>
          <p className="empty-state">
            No results matched <code>{lastSearchedQuery}</code>. Try broadening your keywords,
            clearing active filters, or switching between Open issues and Repositories.
          </p>
        </div>
      )}

      {!loading && !error && activeItems.length > 0 && (
        <>
          <div className="results-summary">
            <p className="result-count">
              Showing {activeItems.length} of {total.toLocaleString()} matching results (page{" "}
              {page} of {maxPage})
            </p>
            {incompleteResults && (
              <p className="notice warning" role="status">
                GitHub returned partial results due to query complexity.
              </p>
            )}
          </div>

          <div className="results-list">
            {mode === "repositories" &&
              repositories.map((repo) => {
                const key = getOpportunityKey("repository", repo.id);
                const savedMatch = findSavedOpportunityMatch(
                  savedItems,
                  "repository",
                  repo.id,
                );
                const isPending = pendingKeys.has(key);

                return (
                  <OpportunityCard
                    key={repo.id}
                    opportunityType="repository"
                    title={repo.full_name}
                    htmlUrl={repo.html_url}
                    description={repo.description}
                    badgeText={repo.language || "Language not specified"}
                    stars={repo.stargazers_count}
                    openIssuesCount={repo.open_issues_count}
                    updatedAt={repo.updated_at}
                    isSaved={Boolean(savedMatch)}
                    isPending={isPending}
                    isCheckingSaved={isCheckingInitialSaved}
                    pendingLabel={savedMatch ? "Removing…" : "Saving…"}
                    isConfirmingRemove={confirmingKey === key}
                    isQualifying={qualifyingKeys.has(key)}
                    qualification={qualifications.get(key) ?? null}
                    qualificationError={qualificationErrors.get(key) ?? null}
                    isInspecting={inspectingKey === key}
                    onSave={() =>
                      void handleSaveOpportunity(repositoryToOpportunityRequest(repo))
                    }
                    onRemove={
                      savedMatch
                        ? () => void handleRemoveOpportunity(savedMatch)
                        : undefined
                    }
                    onRequestConfirmRemove={
                      savedMatch ? () => setConfirmingKey(key) : undefined
                    }
                    onCancelConfirmRemove={() => setConfirmingKey(null)}
                    onConfirmRemove={
                      savedMatch
                        ? () => void handleRemoveOpportunity(savedMatch)
                        : undefined
                    }
                    onQualify={() => void handleQualifyTarget(key, repo.html_url)}
                    onInspect={() =>
                      void handleInspectRepository(key, repo.html_url, savedMatch?.id)
                    }
                  />
                );
              })}

            {mode === "issues" &&
              issues.map((issue) => {
                const key = getOpportunityKey("issue", issue.id);
                const savedMatch = findSavedOpportunityMatch(
                  savedItems,
                  "issue",
                  issue.id,
                );
                const isPending = pendingKeys.has(key);

                return (
                  <OpportunityCard
                    key={issue.id}
                    opportunityType="issue"
                    title={issue.title}
                    htmlUrl={issue.html_url}
                    subtitle={extractRepoFullName(issue.repository_url)}
                    badgeText={`#${issue.number}`}
                    labels={issue.labels}
                    comments={issue.comments}
                    updatedAt={issue.updated_at}
                    isSaved={Boolean(savedMatch)}
                    isPending={isPending}
                    isCheckingSaved={isCheckingInitialSaved}
                    pendingLabel={savedMatch ? "Removing…" : "Saving…"}
                    isConfirmingRemove={confirmingKey === key}
                    isQualifying={qualifyingKeys.has(key)}
                    qualification={qualifications.get(key) ?? null}
                    qualificationError={qualificationErrors.get(key) ?? null}
                    isInspecting={inspectingKey === key}
                    onSave={() =>
                      void handleSaveOpportunity(issueToOpportunityRequest(issue))
                    }
                    onRemove={
                      savedMatch
                        ? () => void handleRemoveOpportunity(savedMatch)
                        : undefined
                    }
                    onRequestConfirmRemove={
                      savedMatch ? () => setConfirmingKey(key) : undefined
                    }
                    onCancelConfirmRemove={() => setConfirmingKey(null)}
                    onConfirmRemove={
                      savedMatch
                        ? () => void handleRemoveOpportunity(savedMatch)
                        : undefined
                    }
                    onQualify={() => void handleQualifyTarget(key, issue.html_url)}
                    onInspect={() =>
                      void handleInspectRepository(key, issue.html_url, savedMatch?.id)
                    }
                  />
                );
              })}
          </div>

          {maxPage > 1 && (
            <nav className="pagination" aria-label="Search results pagination">
              <button
                type="button"
                className="page-button"
                disabled={loading || page <= 1}
                onClick={() => handlePageChange(page - 1)}
              >
                Previous
              </button>
              <span className="page-status">
                Page {page} of {maxPage}
              </span>
              <button
                type="button"
                className="page-button"
                disabled={loading || page >= maxPage}
                onClick={() => handlePageChange(page + 1)}
              >
                Next
              </button>
            </nav>
          )}
        </>
      )}
      </div>
      </div>

      <div role="tabpanel" id={panelId("saved")} aria-labelledby={tabId("saved")} hidden={section !== "saved"}>
      <SavedOpportunitiesPanel
        items={savedItems}
        totalCount={savedTotal}
        loading={savedLoading}
        loadingMore={savedLoadingMore}
        error={savedError}
        filter={savedFilter}
        pendingKeys={pendingKeys}
        confirmingKey={confirmingKey}
        qualifyingKeys={qualifyingKeys}
        qualifications={qualifications}
        qualificationErrors={qualificationErrors}
        inspectingKey={inspectingKey}
        feedback={null}
        onFilterChange={setSavedFilter}
        onRefresh={() => void loadSavedOpportunities()}
        onLoadMore={() => void loadSavedOpportunities({ appendPage: savedPage + 1 })}
        onRemove={(item) => void handleRemoveOpportunity(item)}
        onRequestConfirmRemove={(key) => setConfirmingKey(key)}
        onCancelConfirmRemove={() => setConfirmingKey(null)}
        onQualify={(key, url) => void handleQualifyTarget(key, url)}
        onInspect={(key, url, id) => void handleInspectRepository(key, url, id)}
        onDismissFeedback={() => {}}
        onBrowseStarter={handleBrowseStarter}
      />
      </div>

      <div role="tabpanel" id={panelId("contexts")} aria-labelledby={tabId("contexts")} hidden={section !== "contexts"}>
      <ContextWorkspace
        contexts={contexts}
        activeContext={activeContext}
        loadingList={contextsLoading}
        inspecting={inspectingKey !== null}
        deletingId={deletingContextId}
        error={contextError}
        onSelectContext={setActiveContext}
        onInspectUrl={(url, ref) =>
          void handleInspectRepository(`manual:${url}`, url, undefined, ref)
        }
        onCancelInspect={() => {
          inspectAbortRef.current?.abort();
          setInspectingKey(null);
        }}
        onDeleteContext={(id) => void handleDeleteContext(id)}
        onRefreshContexts={() => void loadContexts()}
      />
      </div>

      <div role="tabpanel" id={panelId("tasks")} aria-labelledby={tabId("tasks")} hidden={section !== "tasks"}>
      <TaskWorkspace
        currentUserLogin={authState?.user?.login ?? null}
        activeContext={activeContext}
        tasks={tasks}
        activeTask={activeTask}
        loadingList={tasksLoading}
        creating={creatingTask}
        planningTaskId={planningTaskId}
        executingTaskId={executingTaskId}
        validatingTaskId={validatingTaskId}
        reviewingTaskId={reviewingTaskId}
        creatingPrTaskId={creatingPrTaskId}
        syncingPrId={syncingPrId}
        deletingTaskId={deletingTaskId}
        retryingTaskId={retryingTaskId}
        cancellingTaskId={cancellingTaskId}
        workflow={activeWorkflow}
        workflowBusy={workflowBusy}
        error={taskError}
        onSelectTask={(id) => void handleSelectTask(id)}
        onCreateTask={(input) => void handleCreateTask(input)}
        onGeneratePlan={(id) => void handleGeneratePlan(id)}
        onExecuteTask={(id) => void handleExecuteTask(id)}
        onValidateTask={(id) => void handleValidateTask(id)}
        onApproveTask={(id, input) => void handleApproveTask(id, input)}
        onRejectTask={(id, comment) => void handleRejectTask(id, comment)}
        onReviseTask={(id, comment) => void handleReviseTask(id, comment)}
        onCreatePullRequest={(id, input) => void handleCreatePullRequest(id, input)}
        onSyncPullRequest={(prId, taskId) => void handleSyncPullRequest(prId, taskId)}
        onDeleteTask={(id) => void handleDeleteTask(id)}
        onRetryTask={(id) => void handleRetryTask(id)}
        onCancelTask={(id) => void handleCancelTask(id)}
        onStartWorkflow={(id) => void handleStartWorkflow(id)}
        onRefreshWorkflow={(id) => void handleRefreshWorkflow(id)}
        onPauseWorkflow={(id) => void handlePauseWorkflow(id)}
        onResumeWorkflow={(id) => void handleResumeWorkflow(id)}
        onRetryWorkflow={(id) => void handleRetryWorkflow(id)}
        onRefreshTasks={() => void loadTasks()}
      />
      </div>

      <div role="tabpanel" id={panelId("settings")} aria-labelledby={tabId("settings")} hidden={section !== "settings"}>
      <OperationsPanel
        metrics={metrics}
        sandboxQuota={sandboxQuota}
        readiness={readiness}
        preferences={preferences}
        jobs={jobs}
        lastBackendSyncAt={lastBackendSyncAt}
        lastBackendSyncError={lastBackendSyncError}
        loading={opsLoading}
        savingPrefs={savingPrefs}
        runningJob={runningJob}
        onRefresh={() => void loadOperations()}
        onSavePreferences={(payload) => void handleSavePreferences(payload)}
        onEnqueueJob={(jobType) => void handleEnqueueJob(jobType)}
        onRunNextJob={() => void handleRunNextJob()}
        onCancelJob={(jobId) => void handleCancelJob(jobId)}
        onOpenTask={(taskId) => {
          void handleSelectTask(taskId);
          onNavigateSection?.("#tasks");
        }}
      />
      </div>
    </div>
  );
}
