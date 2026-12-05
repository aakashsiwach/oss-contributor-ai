import { formatUpdatedDate, isSafeHttpUrl } from "../lib/discovery";
import type { QualificationReport } from "../lib/intelligence";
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
  isQualifying?: boolean;
  qualification?: QualificationReport | null;
  qualificationError?: string | null;
  isInspecting?: boolean;
  onSave?: () => void;
  onRemove?: () => void;
  onRequestConfirmRemove?: () => void;
  onCancelConfirmRemove?: () => void;
  onConfirmRemove?: () => void;
  onQualify?: () => void;
  onInspect?: () => void;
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
  isQualifying = false,
  qualification = null,
  qualificationError = null,
  isInspecting = false,
  onSave,
  onRemove,
  onRequestConfirmRemove,
  onCancelConfirmRemove,
  onConfirmRemove,
  onQualify,
  onInspect,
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
          {/* Saved items have no source update time; show nothing rather than "Updated unknown". */}
          {updatedAt && formatUpdatedDate(updatedAt) !== "unknown" && (
            <span>Updated {formatUpdatedDate(updatedAt)}</span>
          )}
          {savedAt && formatUpdatedDate(savedAt) !== "unknown" && <span>Saved {formatUpdatedDate(savedAt)}</span>}
        </div>

        {(onSave || onRemove || onConfirmRemove || onQualify || onInspect) && (
          <div className="card-actions">
            {onQualify && (
              <button
                type="button"
                className="page-button action-compact"
                disabled={isQualifying}
                aria-busy={isQualifying}
                onClick={onQualify}
              >
                {isQualifying && <span className="spinner" aria-hidden="true" />}
                <span>{isQualifying ? "Qualifying…" : qualification ? "Re-check fit" : "Qualify"}</span>
              </button>
            )}

            {onInspect && (
              <button
                type="button"
                className="page-button action-compact"
                disabled={isInspecting}
                aria-busy={isInspecting}
                onClick={onInspect}
              >
                {isInspecting && <span className="spinner" aria-hidden="true" />}
                <span>{isInspecting ? "Inspecting…" : "Inspect context"}</span>
              </button>
            )}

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

      {qualificationError && (
        <div className="notice error qualification-notice" role="alert">
          <p>{qualificationError}</p>
        </div>
      )}

      {qualification && (
        <div className="qualification-panel" aria-label="Readiness qualification">
          <div className="qualification-header">
            <span
              className={`readiness-pill readiness-${qualification.readiness_tier}`}
            >
              {qualification.readiness_tier.toUpperCase()} · {qualification.score}/100
            </span>
            {qualification.warnings.length > 0 && (
              <span className="qualification-warning-summary">
                {qualification.warnings.join(" ")}
              </span>
            )}
          </div>
          <ul className="qualification-signals">
            {qualification.signals.map((sig) => (
              <li key={sig.id} className={`signal-item signal-${sig.status}`}>
                <span className="signal-badge">{sig.status.toUpperCase()}</span>
                <strong>{sig.label}:</strong> {sig.detail}
              </li>
            ))}
          </ul>
          {qualification.competing_prs.length > 0 && (
            <p className="competing-prs">
              Competing open PRs:{" "}
              {qualification.competing_prs.map((pr, idx) => (
                <span key={pr.number}>
                  {idx > 0 ? ", " : ""}
                  <a href={pr.html_url} target="_blank" rel="noopener noreferrer">
                    #{pr.number} ({pr.title})
                  </a>
                </span>
              ))}
            </p>
          )}
        </div>
      )}
    </article>
  );
}
