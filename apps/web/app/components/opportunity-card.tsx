import { formatUpdatedDate, isSafeHttpUrl } from "../lib/discovery";
import type { OpportunityType } from "../lib/opportunities";

export type OpportunityCardProps = {
  opportunityType: OpportunityType;
  title: string;
  htmlUrl: string;
  subtitle?: string | null;
  description?: string | null;
  badgeText?: string | null;
  labels?: readonly string[];
  stars?: number | null;
  openIssuesCount?: number | null;
  comments?: number | null;
  updatedAt?: string | null;
  savedAt?: string | null;
  isSaved?: boolean;
  isPending?: boolean;
  pendingLabel?: string;
  onSave?: () => void;
  onRemove?: () => void;
};

export default function OpportunityCard({
  opportunityType,
  title,
  htmlUrl,
  subtitle,
  description,
  badgeText,
  labels = [],
  stars,
  openIssuesCount,
  comments,
  updatedAt,
  savedAt,
  isSaved = false,
  isPending = false,
  pendingLabel,
  onSave,
  onRemove,
}: OpportunityCardProps) {
  const typeLabel = opportunityType === "repository" ? "Repository" : "Issue";

  return (
    <article className="result-card">
      <div className="result-title">
        <div className="result-heading">
          <span
            className={
              opportunityType === "repository"
                ? "type-badge type-repository"
                : "type-badge type-issue"
            }
          >
            {typeLabel}
          </span>
          {isSafeHttpUrl(htmlUrl) ? (
            <a href={htmlUrl} target="_blank" rel="noopener noreferrer">
              {title}
            </a>
          ) : (
            <span>{title}</span>
          )}
        </div>
        {badgeText && <span className="badge">{badgeText}</span>}
      </div>

      {subtitle && <p className="repo-name">{subtitle}</p>}
      {description !== undefined && opportunityType === "repository" && (
        <p>{description || "No description provided."}</p>
      )}

      {labels.length > 0 && (
        <div className="labels">
          {labels.map((label) => (
            <span key={label}>{label}</span>
          ))}
        </div>
      )}

      <div className="result-footer">
        <div className="result-meta">
          {typeof stars === "number" && <span>★ {stars.toLocaleString()}</span>}
          {typeof openIssuesCount === "number" && (
            <span>{openIssuesCount.toLocaleString()} open issues</span>
          )}
          {typeof comments === "number" && (
            <span>
              {comments} {comments === 1 ? "comment" : "comments"}
            </span>
          )}
          {updatedAt !== undefined && (
            <span>Updated {formatUpdatedDate(updatedAt)}</span>
          )}
          {savedAt && <span>Saved {formatUpdatedDate(savedAt)}</span>}
        </div>

        {(onSave || onRemove) && (
          <div className="card-actions">
            {isSaved && (
              <span className="saved-pill" aria-label="Already saved">
                Saved
              </span>
            )}
            {!isSaved && onSave && (
              <button
                type="button"
                className="save-button"
                disabled={isPending}
                aria-busy={isPending}
                onClick={onSave}
              >
                {isPending ? pendingLabel ?? "Saving…" : "Save opportunity"}
              </button>
            )}
            {onRemove && (isSaved || !onSave) && (
              <button
                type="button"
                className="remove-button"
                disabled={isPending}
                aria-busy={isPending}
                onClick={onRemove}
              >
                {isPending ? pendingLabel ?? "Removing…" : "Remove"}
              </button>
            )}
          </div>
        )}
      </div>
    </article>
  );
}
