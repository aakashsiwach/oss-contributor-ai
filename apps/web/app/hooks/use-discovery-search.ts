"use client";

import { type FormEvent, useEffect, useRef, useState } from "react";
import type { ToastItem } from "../components/toast-region";
import { type ApiClient, ApiClientError } from "../lib/api-client";
import {
  buildStructuredSearchSpec,
  collectRequestedLabels,
  composeDiscoveryQuery,
  DEFAULT_DISCOVERY_FILTERS,
  DEFAULT_QUERY_BY_MODE,
  type DiscoveryFilters,
  EXAMPLE_QUERIES,
  type Issue,
  MAX_ISSUE_LABELS,
  type Repository,
  sanitizeLabelFilter,
  type SearchMode,
  type SortField,
  type SortOrder,
} from "../lib/discovery";

type UseDiscoverySearchOptions = {
  apiClient: ApiClient;
  pushToast: (toast: Omit<ToastItem, "id">) => void;
};

/**
 * GitHub search state for the Discover tab: query, structured filters, sorting,
 * pagination, results and rate-limit countdown. Extracted from DiscoveryDashboard
 * without behaviour change.
 */
export type DiscoverySearch = ReturnType<typeof useDiscoverySearch>;

export function useDiscoverySearch({ apiClient, pushToast }: UseDiscoverySearchOptions) {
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

  const searchAbortRef = useRef<AbortController | null>(null);
  const queryInputRef = useRef<HTMLInputElement | null>(null);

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

  return {
    mode,
    setMode,
    query,
    setQuery,
    filters,
    setFilters,
    perPage,
    setPerPage,
    page,
    setPage,
    sort,
    setSort,
    order,
    setOrder,
    repositories,
    setRepositories,
    issues,
    setIssues,
    total,
    setTotal,
    incompleteResults,
    setIncompleteResults,
    hasSearched,
    setHasSearched,
    lastSearchedQuery,
    setLastSearchedQuery,
    loading,
    setLoading,
    error,
    setError,
    isRateLimited,
    setIsRateLimited,
    retryCountdownSeconds,
    setRetryCountdownSeconds,
    searchAbortRef,
    queryInputRef,
    executeSearch,
    handleSubmit,
    handleModeChange,
    handleExampleClick,
    handleBrowseStarter,
    updateFilters,
    handleToggleIssueLabel,
    handleApplyCustomLabel,
    handleResetFilters,
    handleSortChange,
    handleOrderChange,
    handlePerPageChange,
    handlePageChange,
  };
}
