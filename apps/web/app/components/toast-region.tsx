export type ToastItem = {
  id: string;
  kind: "success" | "error";
  message: string;
  actionLabel?: string;
  onAction?: () => void;
};

export type ToastRegionProps = {
  toasts: readonly ToastItem[];
  onDismiss: (id: string) => void;
};

export default function ToastRegion({ toasts, onDismiss }: ToastRegionProps) {
  if (toasts.length === 0) {
    return null;
  }

  return (
    <aside className="toast-region" aria-label="Notifications">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className={toast.kind === "success" ? "toast toast-success" : "toast toast-error"}
          role={toast.kind === "success" ? "status" : "alert"}
          aria-live={toast.kind === "success" ? "polite" : "assertive"}
        >
          <p className="toast-message">{toast.message}</p>
          <div className="toast-actions">
            {toast.actionLabel && toast.onAction && (
              <button
                type="button"
                className="toast-action-button"
                onClick={toast.onAction}
              >
                {toast.actionLabel}
              </button>
            )}
            <button
              type="button"
              className="dismiss-button"
              onClick={() => onDismiss(toast.id)}
              aria-label="Dismiss notification"
            >
              Dismiss
            </button>
          </div>
        </div>
      ))}
    </aside>
  );
}
