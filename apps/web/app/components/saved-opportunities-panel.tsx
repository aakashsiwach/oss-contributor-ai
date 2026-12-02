import OpportunityCard from "./opportunity-card";
import type { QualificationReport } from "../lib/intelligence";
import {
  filterSavedOpportunities,
  getOpportunityKey,
  type OpportunityFilter,
  type SavedOpportunity,
} from "../lib/opportunities";

export type ActionFeedback = {
  kind: "success" | "error";
  message: string;
};

export type SavedOpportunitiesPanelProps = {
  items: readonly SavedOpportunity[];
  totalCount?: number;
  loading: boolean;
  loadingMore?: boolean;
  error: string;
  filter: OpportunityFilter;
  pendingKeys: ReadonlySet<string>;
  confirmingKey?: string | null;
  qualifyingKeys?: ReadonlySet<string>;
  qualifications?: ReadonlyMap<string, QualificationReport>;
  qualificationErrors?: ReadonlyMap<string, string>;
  inspectingKey?: string | null;
  feedback: ActionFeedback | null;
  onFilterChange: (filter: OpportunityFilter) => void;
  onRefresh: () => void;
  onLoadMore?: () => void;
  onRemove: (item: SavedOpportunity) => void;
  onRequestConfirmRemove?: (key: string) => void;
  onCancelConfirmRemove?: () => void;
  onQualify?: (key: string, githubUrl: string) => void;
  onInspect?: (key: string, githubUrl: string, opportunityId: string) => void;
  onDismissFeedback: () => void;
  onBrowseStarter?: (mode: "issues" | "repositories") => void;
};

export default function SavedOpportunitiesPanel({
  items,
  totalCount,
  loading,
  loadingMore = false,
  error,
  filter,
  pendingKeys,
  confirmingKey = null,
  qualifyingKeys,
  qualifications,
  qualificationErrors,
  inspectingKey = null,
  feedback,
  onFilterChange,
  onRefresh,
  onLoadMore,
  onRemove,
  onRequestConfirmRemove,
  onCancelConfirmRemove,
  onQualify,
  onInspect,
  onDismissFeedback,
  onBrowseStarter,
}: SavedOpportunitiesPanelProps) {
  const issueCount = items.filter((item) => item.opportunity_type === "issue").length;
  const repoCount = items.filter((item) => item.opportunity_type === "repository").length;
  const visibleItems = filterSavedOpportunities(items, filter);
  const resolvedTotal = Math.max(items.length, totalCount ?? items.length);
  const hasMore = resolvedTotal > items.length;

  return (
    <section id="saved" className="saved-section" aria-labelledby="saved-opportunities-title">
      <div className="section-heading saved-heading">
        <div>
          <p className="eyebrow">STAGE 1 · SAVED OPPORTUNITIES</p>
          <h2 id="saved-opportunities-title">
            Saved opportunities ({resolvedTotal})
          </h2>
          <p>
            Track repositories and open issues you want to investigate next.
          </p>
        </div>
        <button
          type="button"
          className="retry-button"
          onClick={onRefresh}
          disabled={loading || loadingMore}
          aria-busy={loading}
        >
          {loading && <span className="spinner" aria-hidden="true" />}
          <span>{loading ? "Refreshing…" : "Refresh saved"}</span>
        </button>
      </div>

      <div className="saved-toolbar">
        <div className="filter-chips" role="group" aria-label="Filter saved opportunities by type">
          <button
            type="button"
            className={filter === "all" ? "chip active" : "chip"}
            aria-pressed={filter === "all"}
            onClick={() => onFilterChange("all")}
          >
            All ({items.length})
          </button>
          <button
            type="button"
            className={filter === "issue" ? "chip active" : "chip"}
            aria-pressed={filter === "issue"}
            onClick={() => onFilterChange("issue")}
          >
            Issues ({issueCount})
          </button>
          <button
            type="button"
            className={filter === "repository" ? "chip active" : "chip"}
            aria-pressed={filter === "repository"}
            onClick={() => onFilterChange("repository")}
          >
            Repositories ({repoCount})
          </button>
        </div>

        {loading && items.length > 0 && (
          <span className="refreshing-badge" role="status" aria-live="polite">
            <span className="spinner" aria-hidden="true" />
            Syncing saved list…
          </span>
        )}
      </div>

      {feedback && (
        <div
          className={feedback.kind === "success" ? "notice success" : "notice error"}
          role={feedback.kind === "success" ? "status" : "alert"}
        >
          <p>{feedback.message}</p>
          <button
            type="button"
            className="dismiss-button"
            onClick={onDismissFeedback}
            aria-label="Dismiss notification"
          >
            Dismiss
          </button>
        </div>
      )}

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
          <button
            type="button"
            className="retry-button"
            onClick={onRefresh}
            disabled={loading}
          >
            Retry loading
          </button>
        </div>
      )}

      {loading && items.length === 0 && (
        <div className="results-list" aria-busy="true" aria-live="polite">
          <p className="empty-state">Loading saved opportunities…</p>
          {[0, 1].map((skeleton) => (
            <div className="result-card skeleton-card" key={skeleton} aria-hidden="true">
              <div className="skeleton-line skeleton-title" />
              <div className="skeleton-line skeleton-body" />
              <div className="skeleton-line skeleton-meta" />
            </div>
          ))}
        </div>
      )}

      {!loading && !error && items.length === 0 && (
        <div className="empty-panel empty-saved-panel" role="status">
          <p className="empty-title">No saved opportunities yet</p>
          <p className="empty-state">
            Bookmark repositories or beginner-friendly open issues from Discovery above to build
            your contribution shortlist.
          </p>
          {onBrowseStarter && (
            <div className="empty-actions">
              <button
                type="button"
                className="save-button"
                onClick={() => onBrowseStarter("issues")}
              >
                Browse good first issues
              </button>
              <button
                type="button"
                className="page-button"
                onClick={() => onBrowseStarter("repositories")}
              >
                Explore repositories
              </button>
            </div>
          )}
        </div>
      )}

      {!loading && !error && items.length > 0 && visibleItems.length === 0 && (
        <div className="empty-panel" role="status">
          <p className="empty-title">
            No saved {filter === "issue" ? "issues" : "repositories"}
          </p>
          <p className="empty-state">
            You have {items.length} saved {items.length === 1 ? "opportunity" : "opportunities"} in
            other categories.{" "}
            <button
              type="button"
              className="inline-link-button"
              onClick={() => onFilterChange("all")}
            >
              Show all saved opportunities
            </button>
          </p>
        </div>
      )}

      {visibleItems.length > 0 && (
        <>
          <div className="results-list">
            {visibleItems.map((item) => {
              const key = getOpportunityKey(item.opportunity_type, item.github_id);
              const isPending = pendingKeys.has(key);
              const isConfirming = confirmingKey === key;
              const isQualifying = qualifyingKeys?.has(key) ?? false;
              const qualification = qualifications?.get(key) ?? null;
              const qualificationError = qualificationErrors?.get(key) ?? null;
              return (
                <OpportunityCard
                  key={item.id}
                  opportunityType={item.opportunity_type}
                  title={item.title}
                  htmlUrl={item.html_url}
                  subtitle={
                    item.opportunity_type === "issue" ? item.repository_full_name : undefined
                  }
                  description={
                    item.opportunity_type === "repository" ? item.description : undefined
                  }
                  badgeText={
                    item.opportunity_type === "issue" && item.issue_number !== null
                      ? `#${item.issue_number}`
                      : item.language || null
                  }
                  labels={item.labels}
                  stars={item.stargazers_count}
                  comments={item.comments}
                  updatedAt={item.updated_at}
                  savedAt={item.saved_at}
                  isPending={isPending}
                  pendingLabel="Removing…"
                  isConfirmingRemove={isConfirming}
                  isQualifying={isQualifying}
                  qualification={qualification}
                  qualificationError={qualificationError}
                  isInspecting={inspectingKey === key}
                  onRemove={() => onRemove(item)}
                  onRequestConfirmRemove={
                    onRequestConfirmRemove ? () => onRequestConfirmRemove(key) : undefined
                  }
                  onCancelConfirmRemove={onCancelConfirmRemove}
                  onConfirmRemove={() => onRemove(item)}
                  onQualify={onQualify ? () => onQualify(key, item.html_url) : undefined}
                  onInspect={
                    onInspect ? () => onInspect(key, item.html_url, item.id) : undefined
                  }
                />
              );
            })}
          </div>

          {hasMore && (
            <div className="saved-pagination">
              <p className="result-count">
                Showing {items.length} of {resolvedTotal} saved opportunities
              </p>
              {onLoadMore && (
                <button
                  type="button"
                  className="page-button"
                  disabled={loading || loadingMore}
                  aria-busy={loadingMore}
                  onClick={onLoadMore}
                >
                  {loadingMore && <span className="spinner" aria-hidden="true" />}
                  <span>{loadingMore ? "Loading more…" : "Load more saved"}</span>
                </button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
