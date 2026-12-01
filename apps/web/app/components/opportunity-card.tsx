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
  isCheckingSaved?: boolean;
  pendingLabel?: string;
  isConfirmingRemove?: boolean;
  onSave?: () => void;
  onRemove?: () => void;
  onRequestConfirmRemove?: () => void;
  onCancelConfirmRemove?: () => void;
  onConfirmRemove?: () => void;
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
  isCheckingSaved = false,
  pendingLabel,
  isConfirmingRemove = false,
  onSave,
  onRemove,
  onRequestConfirmRemove,
  onCancelConfirmRemove,
  onConfirmRemove,
}: OpportunityCardProps) {
  const typeLabel = opportunityType === "repository" ? "Repository" : "Issue";
  const saveBlocked = isPending || isCheckingSaved;

  function handleRemoveClick() {
    if (onRequestConfirmRemove) {
      onRequestConfirmRemove();
      return;
    }
    onRemove?.();
  }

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

        {(onSave || onRemove || onConfirmRemove) && (
          <div className="card-actions">
            {isSaved && !isConfirmingRemove && (
              <span className="saved-pill" aria-label="Saved opportunity">
                Saved
              </span>
            )}

            {!isSaved && onSave && (
              <button
                type="button"
                className="save-button"
                disabled={saveBlocked}
                aria-busy={saveBlocked}
                onClick={onSave}
              >
                {saveBlocked && <span className="spinner" aria-hidden="true" />}
                <span>
                  {isPending
                    ? pendingLabel ?? "Saving…"
                    : isCheckingSaved
                      ? "Checking…"
                      : "Save opportunity"}
                </span>
              </button>
            )}

            {(onRemove || onConfirmRemove) && (isSaved || !onSave) && !isConfirmingRemove && (
              <button
                type="button"
                className="remove-button"
                disabled={isPending}
                aria-busy={isPending}
                onClick={handleRemoveClick}
              >
                {isPending && <span className="spinner" aria-hidden="true" />}
                <span>{isPending ? pendingLabel ?? "Removing…" : "Remove"}</span>
              </button>
            )}

            {isConfirmingRemove && (
              <div
                className="confirm-remove-group"
                role="group"
                aria-label={`Confirm removing ${title}`}
                onKeyDown={(event) => {
                  if (event.key === "Escape" && !isPending) {
                    onCancelConfirmRemove?.();
                  }
                }}
              >
                <span className="confirm-prompt">Remove saved item?</span>
                <button
                  type="button"
                  className="confirm-remove-button"
                  disabled={isPending}
                  aria-busy={isPending}
                  onClick={onConfirmRemove ?? onRemove}
                >
                  {isPending && <span className="spinner" aria-hidden="true" />}
                  <span>{isPending ? "Removing…" : "Confirm remove"}</span>
                </button>
                <button
                  type="button"
                  className="cancel-button"
                  disabled={isPending}
                  onClick={onCancelConfirmRemove}
                >
                  Cancel
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </article>
  );
}
