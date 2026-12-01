import OpportunityCard from "./opportunity-card";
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
  loading: boolean;
  error: string;
  filter: OpportunityFilter;
  pendingKeys: ReadonlySet<string>;
  feedback: ActionFeedback | null;
  onFilterChange: (filter: OpportunityFilter) => void;
  onRefresh: () => void;
  onRemove: (item: SavedOpportunity) => void;
  onDismissFeedback: () => void;
};

export default function SavedOpportunitiesPanel({
  items,
  loading,
  error,
  filter,
  pendingKeys,
  feedback,
  onFilterChange,
  onRefresh,
  onRemove,
  onDismissFeedback,
}: SavedOpportunitiesPanelProps) {
  const issueCount = items.filter((item) => item.opportunity_type === "issue").length;
  const repoCount = items.filter((item) => item.opportunity_type === "repository").length;
  const visibleItems = filterSavedOpportunities(items, filter);

  return (
    <section className="saved-section" aria-labelledby="saved-opportunities-title">
      <div className="section-heading saved-heading">
        <div>
          <p className="eyebrow">STAGE 1 · SAVED OPPORTUNITIES</p>
          <h2 id="saved-opportunities-title">
            Saved opportunities ({items.length})
          </h2>
          <p>
            Track repositories and open issues you want to investigate next.
          </p>
        </div>
        <button
          type="button"
          className="retry-button"
          onClick={onRefresh}
          disabled={loading}
          aria-busy={loading}
        >
          {loading ? "Refreshing…" : "Refresh saved"}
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
        <div className="empty-panel" role="status">
          <p className="empty-title">No saved opportunities yet</p>
          <p className="empty-state">
            Use <strong>Save opportunity</strong> on any discovered repository or open issue above
            to bookmark it here for review.
          </p>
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
        <div className="results-list">
          {visibleItems.map((item) => {
            const key = getOpportunityKey(item.opportunity_type, item.github_id);
            const isPending = pendingKeys.has(key);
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
                onRemove={() => onRemove(item)}
              />
            );
          })}
        </div>
      )}
    </section>
  );
}
