/** Presentation helpers for execution traces, audit trails and backend errors. */

export type AuditActor = { actor: string; actor_login?: string | null };
export type StateTransition = { from_state: string | null; to_state: string | null };

/** Number of trace/audit rows shown before "Show all". */
export const TRACE_PAGE_SIZE = 10;

const SERVICE_ACTORS: Record<string, string> = {
  system: "System",
  "contribution-orchestrator": "Workflow orchestrator",
  "contribution-self-heal": "Self-healing supervisor",
  worker: "Background worker",
};

/** "you", "@login", or a readable service name; never an internal user UUID. */
export function formatActor(event: AuditActor, currentUserLogin?: string | null): string {
  const login = event.actor_login?.trim();
  if (login) {
    return currentUserLogin && login.toLowerCase() === currentUserLogin.toLowerCase() ? "you" : `@${login}`;
  }
  if (event.actor.startsWith("user:")) return "a workspace user";
  if (SERVICE_ACTORS[event.actor]) return SERVICE_ACTORS[event.actor];
  const words = event.actor.replace(/[-_:.]+/g, " ").trim();
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : "Unknown actor";
}

/** A transition whose source and target state are the same carries no information. */
export function isNoOpTransition(event: StateTransition): boolean {
  return Boolean(event.from_state && event.to_state && event.from_state === event.to_state);
}

function humanState(state: string): string {
  return state.replaceAll("_", " ");
}

export type ReadableError = { message: string; raw: string | null };

/**
 * Turn a raw backend/API error into a sentence a user can act on. The original text is
 * returned as ``raw`` (when it differs) so the UI can keep it in a details disclosure.
 */
export function readableError(rawInput: string | null | undefined): ReadableError | null {
  const raw = rawInput?.trim();
  if (!raw) return null;
  const transition = raw.match(/invalid task state transition from '([\w-]+)' to '([\w-]+)'/i);
  if (transition) {
    const [, from, to] = transition;
    return {
      message: `The task was already ${humanState(from)}, so it could not move to ${humanState(to)}. Use “Retry from failed stage” to start a new attempt.`,
      raw,
    };
  }
  const coded = raw.match(/^(\d{3})\s*[:\-–]\s*([\s\S]*)$/);
  const status = coded ? Number(coded[1]) : null;
  const rest = coded ? coded[2].trim() : raw;
  let message: string | null = null;
  if (/rate.?limit|too many requests/i.test(raw) || status === 429) {
    message = "GitHub or the workspace rate limit was reached. The run retries automatically after the cooldown.";
  } else if (status === 401) {
    message = "Your GitHub session expired. Sign in again, then retry.";
  } else if (status === 403) {
    message = "GitHub denied this action. Check the GitHub app's repository access.";
  } else if (status === 404) {
    message = "The repository, issue or task could not be found. It may have been deleted or made private.";
  } else if (status === 409) {
    message = rest
      ? `${rest.charAt(0).toUpperCase()}${rest.slice(1)}${/[.!?]$/.test(rest) ? "" : "."} Refresh and try again.`
      : "The run changed state while this action was in progress. Refresh and try again.";
  } else if (status !== null && status >= 500) {
    message = "The workspace service was temporarily unavailable. The run can be retried.";
  } else if (coded) {
    message = rest || raw;
  }
  if (!message || message === raw) return { message: raw, raw: null };
  return { message, raw };
}

/** The most recent ``limit`` items, or all of them when expanded. */
export function recentItems<T>(items: T[], expanded: boolean, limit: number = TRACE_PAGE_SIZE): T[] {
  return expanded || items.length <= limit ? items : items.slice(-limit);
}
