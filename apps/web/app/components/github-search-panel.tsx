"use client";

import type { DiscoverySearch } from "../hooks/use-discovery-search";
import {
  composeDiscoveryQuery,
  countActiveFilters,
  EXAMPLE_QUERIES,
  hasActiveFilters,
  ISSUE_LABEL_OPTIONS,
  type IssueSort,
  LANGUAGE_OPTIONS,
  MIN_STARS_OPTIONS,
  type RepositorySort,
  sanitizeLabelFilter,
  SORT_OPTIONS_BY_MODE,
  type SortOrder,
} from "../lib/discovery";

/** GitHub search form, filters and example queries for the Discover tab. */
export default function GitHubSearchPanel({ search }: { search: DiscoverySearch }) {
  const {
    executeSearch,
    filters,
    handleApplyCustomLabel,
    handleExampleClick,
    handleModeChange,
    handleOrderChange,
    handlePerPageChange,
    handleResetFilters,
    handleSortChange,
    handleSubmit,
    handleToggleIssueLabel,
    loading,
    mode,
    order,
    perPage,
    query,
    queryInputRef,
    setFilters,
    setPage,
    setQuery,
    sort,
    updateFilters,
  } = search;
  const sortOptions = SORT_OPTIONS_BY_MODE[mode];
  const filtersActive = hasActiveFilters(filters, mode);
  const activeFilterCount = countActiveFilters(filters, mode);
  const previewQuery = composeDiscoveryQuery(query, mode, filters);

  return (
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
  );
}
