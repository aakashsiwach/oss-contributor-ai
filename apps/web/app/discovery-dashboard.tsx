"use client";

import { FormEvent, useEffect, useRef, useState } from "react";
import {
  buildSearchUrl,
  computeMaxPage,
  DEFAULT_API_BASE,
  DEFAULT_QUERY_BY_MODE,
  EXAMPLE_QUERIES,
  extractErrorMessage,
  extractRepoFullName,
  formatUpdatedDate,
  isSafeHttpUrl,
  Issue,
  IssueSort,
  Repository,
  RepositorySort,
  SearchMode,
  SearchResult,
  SORT_OPTIONS_BY_MODE,
  SortField,
  SortOrder,
  validateSearchQuery,
} from "./lib/discovery";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || DEFAULT_API_BASE;

export default function DiscoveryDashboard() {
  const [mode, setMode] = useState<SearchMode>("issues");
  const [query, setQuery] = useState<string>(DEFAULT_QUERY_BY_MODE.issues);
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

  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  async function executeSearch(overrides?: {
    mode?: SearchMode;
    query?: string;
    page?: number;
    perPage?: number;
    sort?: SortField;
    order?: SortOrder;
  }) {
    const targetMode = overrides?.mode ?? mode;
    const rawQuery = overrides?.query ?? query;
    const targetPage = overrides?.page ?? page;
    const targetPerPage = overrides?.perPage ?? perPage;
    const targetSort = overrides?.sort ?? sort;
    const targetOrder = overrides?.order ?? order;

    const validation = validateSearchQuery(rawQuery);
    if (!validation.valid) {
      setError(validation.error);
      setIsRateLimited(false);
      return;
    }

    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setLoading(true);
    setError("");
    setIsRateLimited(false);
    setHasSearched(true);
    setLastSearchedQuery(validation.query);

    try {
      const url = buildSearchUrl(API_BASE, {
        mode: targetMode,
        query: validation.query,
        page: targetPage,
        perPage: targetPerPage,
        sort: targetSort,
        order: targetOrder,
      });

      const response = await fetch(url, {
        cache: "no-store",
        signal: controller.signal,
      });

      if (!response.ok) {
        const payload = await response.json().catch(() => null);
        const parsed = extractErrorMessage(
          response.status,
          payload,
          response.headers.get("Retry-After"),
        );
        setIsRateLimited(parsed.isRateLimit);
        throw new Error(parsed.message);
      }

      const result: SearchResult<Repository | Issue> = await response.json();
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
      setError(err instanceof Error ? err.message : "Unable to reach the API.");
    } finally {
      if (abortControllerRef.current === controller) {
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
    abortControllerRef.current?.abort();
    const isUsingDefault =
      query.trim() === "" || query.trim() === DEFAULT_QUERY_BY_MODE[mode];
    const nextQuery = isUsingDefault ? DEFAULT_QUERY_BY_MODE[nextMode] : query;

    setMode(nextMode);
    setQuery(nextQuery);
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
    setMode(example.mode);
    setQuery(example.query);
    setSort("updated");
    setOrder("desc");
    setPage(1);
    void executeSearch({
      mode: example.mode,
      query: example.query,
      sort: "updated",
      order: "desc",
      page: 1,
    });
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

  const activeItems = mode === "issues" ? issues : repositories;
  const maxPage = computeMaxPage(total, perPage);
  const sortOptions = SORT_OPTIONS_BY_MODE[mode];

  return (
    <section className="discovery" aria-labelledby="discovery-title">
      <div className="section-heading">
        <div>
          <p className="eyebrow">STAGE 1 · LIVE DISCOVERY</p>
          <h2 id="discovery-title">Find your next contribution</h2>
          <p>Search public GitHub repositories and open issues. Results are read-only.</p>
        </div>
        <span className="api-note">API: {API_BASE}</span>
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
                ? "Try good first issue, help wanted language:typescript..."
                : "Try language:python stars:>100, topic:fastapi..."
            }
          />
          <button className="search-button" type="submit" disabled={loading}>
            {loading ? "Searching…" : "Search GitHub"}
          </button>
        </form>

        <div className="search-controls">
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
          Run a search or pick an example query above to explore contribution opportunities.
        </p>
      )}

      {!loading && !error && hasSearched && activeItems.length === 0 && (
        <div className="empty-panel" role="status">
          <p className="empty-title">
            No matching {mode === "issues" ? "open issues" : "repositories"} found
          </p>
          <p className="empty-state">
            No results matched <code>{lastSearchedQuery}</code>. Try broadening your keywords,
            removing strict qualifiers, or switching between Open issues and Repositories.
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
              repositories.map((repo) => (
                <article className="result-card" key={repo.id}>
                  <div className="result-title">
                    {isSafeHttpUrl(repo.html_url) ? (
                      <a href={repo.html_url} target="_blank" rel="noopener noreferrer">
                        {repo.full_name}
                      </a>
                    ) : (
                      <span>{repo.full_name}</span>
                    )}
                    <span className="badge">{repo.language || "Language not specified"}</span>
                  </div>
                  <p>{repo.description || "No description provided."}</p>
                  <div className="result-meta">
                    <span>★ {repo.stargazers_count.toLocaleString()}</span>
                    <span>{repo.open_issues_count.toLocaleString()} open issues</span>
                    <span>Updated {formatUpdatedDate(repo.updated_at)}</span>
                  </div>
                </article>
              ))}

            {mode === "issues" &&
              issues.map((issue) => (
                <article className="result-card" key={issue.id}>
                  <div className="result-title">
                    {isSafeHttpUrl(issue.html_url) ? (
                      <a href={issue.html_url} target="_blank" rel="noopener noreferrer">
                        {issue.title}
                      </a>
                    ) : (
                      <span>{issue.title}</span>
                    )}
                    <span className="badge">#{issue.number}</span>
                  </div>
                  <p className="repo-name">{extractRepoFullName(issue.repository_url)}</p>
                  {issue.labels.length > 0 && (
                    <div className="labels">
                      {issue.labels.map((label) => (
                        <span key={label}>{label}</span>
                      ))}
                    </div>
                  )}
                  <div className="result-meta">
                    <span>{issue.comments} comments</span>
                    <span>Updated {formatUpdatedDate(issue.updated_at)}</span>
                  </div>
                </article>
              ))}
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
    </section>
  );
}
