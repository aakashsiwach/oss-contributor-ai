"use client";

import { FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import OpportunityCard from "./components/opportunity-card";
import SavedOpportunitiesPanel, {
  type ActionFeedback,
} from "./components/saved-opportunities-panel";
import { ApiClientError, createApiClient } from "./lib/api-client";
import {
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
  MIN_STARS_OPTIONS,
  type Repository,
  type RepositorySort,
  sanitizeLabelFilter,
  type SearchMode,
  SORT_OPTIONS_BY_MODE,
  type SortField,
  type SortOrder,
  validateSearchQuery,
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

type ScopedFeedback = ActionFeedback & {
  scope: "discovery" | "saved";
};

export default function DiscoveryDashboard() {
  const apiClient = useMemo(() => createApiClient(), []);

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

  const [savedItems, setSavedItems] = useState<SavedOpportunity[]>([]);
  const [savedLoading, setSavedLoading] = useState<boolean>(true);
  const [savedError, setSavedError] = useState<string>("");
  const [savedFilter, setSavedFilter] = useState<OpportunityFilter>("all");
  const [pendingKeys, setPendingKeys] = useState<Set<string>>(() => new Set());
  const [feedback, setFeedback] = useState<ScopedFeedback | null>(null);

  const searchAbortRef = useRef<AbortController | null>(null);
  const savedAbortRef = useRef<AbortController | null>(null);
  const pendingKeysRef = useRef<Set<string>>(new Set());

  const loadSavedOpportunities = useCallback(async () => {
    savedAbortRef.current?.abort();
    const controller = new AbortController();
    savedAbortRef.current = controller;

    setSavedLoading(true);
    setSavedError("");

    try {
      const response = await apiClient.listOpportunities(controller.signal);
      if (controller.signal.aborted) {
        return;
      }
      setSavedItems(response.items);
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") {
        return;
      }
      setSavedError(
        err instanceof Error ? err.message : "Unable to load saved opportunities.",
      );
    } finally {
      if (savedAbortRef.current === controller) {
        setSavedLoading(false);
      }
    }
  }, [apiClient]);

  useEffect(() => {
    void loadSavedOpportunities();
    return () => {
      searchAbortRef.current?.abort();
      savedAbortRef.current?.abort();
    };
  }, [loadSavedOpportunities]);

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

    const composedQuery = composeDiscoveryQuery(rawQuery, targetMode, targetFilters);
    const validation = validateSearchQuery(composedQuery);
    if (!validation.valid) {
      setError(validation.error);
      setIsRateLimited(false);
      return;
    }

    searchAbortRef.current?.abort();
    const controller = new AbortController();
    searchAbortRef.current = controller;

    setLoading(true);
    setError("");
    setIsRateLimited(false);
    setHasSearched(true);
    setLastSearchedQuery(validation.query);

    try {
      const requestParams = {
        query: validation.query,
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
      setIsRateLimited(err instanceof ApiClientError && err.isRateLimit);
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

  function updateFilters(nextFilters: DiscoveryFilters) {
    setFilters(nextFilters);
    setPage(1);
    if (hasSearched) {
      void executeSearch({ filters: nextFilters, page: 1 });
    }
  }

  function handleToggleIssueLabel(labelValue: string) {
    const exists = filters.labels.some(
      (label) => label.toLowerCase() === labelValue.toLowerCase(),
    );
    const nextLabels = exists
      ? filters.labels.filter(
          (label) => label.toLowerCase() !== labelValue.toLowerCase(),
        )
      : [...filters.labels, labelValue];
    updateFilters({ ...filters, labels: nextLabels });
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

  async function handleSaveOpportunity(
    payload: CreateOpportunityRequest,
    scope: "discovery" | "saved" = "discovery",
  ) {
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
      setFeedback({
        scope,
        kind: "error",
        message: `"${payload.title}" is already saved.`,
      });
      return;
    }

    markKeyPending(key, true);
    setFeedback(null);

    try {
      const created = await apiClient.createOpportunity(payload);
      setSavedItems((prev) => {
        if (findSavedOpportunityMatch(prev, created.opportunity_type, created.github_id)) {
          return prev;
        }
        return [created, ...prev];
      });
      setSavedError("");
      setFeedback({
        scope,
        kind: "success",
        message: `Saved "${created.title}" to your opportunities.`,
      });
    } catch (err) {
      if (err instanceof ApiClientError && err.isConflict) {
        void loadSavedOpportunities();
      }
      setFeedback({
        scope,
        kind: "error",
        message:
          err instanceof Error
            ? err.message
            : `Failed to save "${payload.title}".`,
      });
    } finally {
      markKeyPending(key, false);
    }
  }

  async function handleRemoveOpportunity(
    item: SavedOpportunity,
    scope: "discovery" | "saved" = "saved",
  ) {
    const key = getOpportunityKey(item.opportunity_type, item.github_id);
    if (pendingKeysRef.current.has(key)) {
      return;
    }

    markKeyPending(key, true);
    setFeedback(null);

    try {
      await apiClient.deleteOpportunity(item.id);
      setSavedItems((prev) => prev.filter((entry) => entry.id !== item.id));
      setFeedback({
        scope,
        kind: "success",
        message: `Removed "${item.title}" from saved opportunities.`,
      });
    } catch (err) {
      setFeedback({
        scope,
        kind: "error",
        message:
          err instanceof Error
            ? err.message
            : `Failed to remove "${item.title}".`,
      });
    } finally {
      markKeyPending(key, false);
    }
  }

  const activeItems = mode === "issues" ? issues : repositories;
  const maxPage = computeMaxPage(total, perPage);
  const sortOptions = SORT_OPTIONS_BY_MODE[mode];
  const filtersActive = hasActiveFilters(filters, mode);
  const activeFilterCount = countActiveFilters(filters, mode);
  const previewQuery = composeDiscoveryQuery(query, mode, filters);

  return (
    <section className="discovery" aria-labelledby="discovery-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">STAGE 1 · LIVE DISCOVERY</p>
          <h2 id="discovery-title">Find your next contribution</h2>
          <p>
            Search public GitHub repositories and open issues, apply beginner-friendly
            filters, and save opportunities to revisit later.
          </p>
        </div>
        <span className="api-note">API: {apiClient.baseUrl}</span>
      </div>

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
            {loading ? "Searching…" : "Search GitHub"}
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
                />
              </div>
            </>
          ) : (
            <div
              className="filter-chips"
              role="group"
              aria-label="Repository contribution filters"
            >
              <span className="filter-label">Activity:</span>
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
            Composed query: <code>{previewQuery}</code>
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
            {!isRateLimited &&
              " Make sure the FastAPI service is running and NEXT_PUBLIC_API_BASE_URL points to it."}
          </p>
          <button
            type="button"
            className="retry-button"
            onClick={() => void executeSearch()}
            disabled={loading}
          >
            Retry search
          </button>
        </div>
      )}

      {feedback && feedback.scope === "discovery" && (
        <div
          className={feedback.kind === "success" ? "notice success" : "notice error"}
          role={feedback.kind === "success" ? "status" : "alert"}
        >
          <p>{feedback.message}</p>
          <button
            type="button"
            className="dismiss-button"
            onClick={() => setFeedback(null)}
            aria-label="Dismiss notification"
          >
            Dismiss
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
                    pendingLabel={savedMatch ? "Removing…" : "Saving…"}
                    onSave={() =>
                      void handleSaveOpportunity(
                        repositoryToOpportunityRequest(repo),
                        "discovery",
                      )
                    }
                    onRemove={
                      savedMatch
                        ? () => void handleRemoveOpportunity(savedMatch, "discovery")
                        : undefined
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
                    pendingLabel={savedMatch ? "Removing…" : "Saving…"}
                    onSave={() =>
                      void handleSaveOpportunity(
                        issueToOpportunityRequest(issue),
                        "discovery",
                      )
                    }
                    onRemove={
                      savedMatch
                        ? () => void handleRemoveOpportunity(savedMatch, "discovery")
                        : undefined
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

      <SavedOpportunitiesPanel
        items={savedItems}
        loading={savedLoading}
        error={savedError}
        filter={savedFilter}
        pendingKeys={pendingKeys}
        feedback={feedback && feedback.scope === "saved" ? feedback : null}
        onFilterChange={setSavedFilter}
        onRefresh={() => void loadSavedOpportunities()}
        onRemove={(item) => void handleRemoveOpportunity(item, "saved")}
        onDismissFeedback={() => setFeedback(null)}
      />
    </section>
  );
}
