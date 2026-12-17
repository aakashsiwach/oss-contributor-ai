/** Workspace tab model: one flat row of tabs, deep-linkable through the URL hash. */

export const WORKSPACE_TABS = [
  { key: "github", label: "GitHub" },
  { key: "repositories", label: "Repositories" },
  { key: "discover", label: "Discover" },
  { key: "activity", label: "Activity" },
  { key: "saved", label: "Saved" },
  { key: "contexts", label: "Contexts" },
  { key: "tasks", label: "Tasks & PRs" },
  { key: "insights", label: "Builds & Quality" },
  { key: "agents", label: "Agents" },
  { key: "usage", label: "Usage" },
  { key: "settings", label: "Settings" },
] as const;

export type WorkspaceTabKey = (typeof WORKSPACE_TABS)[number]["key"];

export const DEFAULT_WORKSPACE_TAB: WorkspaceTabKey = "discover";

/** Hashes used by earlier builds (and stored in localStorage) that still deep-link. */
const LEGACY_ALIASES: Record<string, WorkspaceTabKey> = {
  overview: "discover",
  "ai-agents": "agents",
  "agent-usage": "usage",
  operations: "settings",
  pipeline: "activity",
};

const TAB_KEYS = new Set<string>(WORKSPACE_TABS.map((tab) => tab.key));

/** Map "#tasks", "tasks", or a legacy hash like "#operations" to a tab key. */
export function resolveWorkspaceTab(value: string | null | undefined): WorkspaceTabKey | null {
  if (!value) return null;
  const key = value.trim().replace(/^#/, "").toLowerCase();
  if (TAB_KEYS.has(key)) return key as WorkspaceTabKey;
  return LEGACY_ALIASES[key] ?? null;
}

export function tabId(key: WorkspaceTabKey): string {
  return `workspace-tab-${key}`;
}

export function panelId(key: WorkspaceTabKey): string {
  return `workspace-panel-${key}`;
}

/** Roving-focus target for arrow/Home/End keys on a horizontal tablist. */
export function nextTabForKey(current: WorkspaceTabKey, key: string): WorkspaceTabKey | null {
  const index = WORKSPACE_TABS.findIndex((tab) => tab.key === current);
  if (index < 0) return null;
  const last = WORKSPACE_TABS.length - 1;
  switch (key) {
    case "ArrowRight":
      return WORKSPACE_TABS[index === last ? 0 : index + 1].key;
    case "ArrowLeft":
      return WORKSPACE_TABS[index === 0 ? last : index - 1].key;
    case "Home":
      return WORKSPACE_TABS[0].key;
    case "End":
      return WORKSPACE_TABS[last].key;
    default:
      return null;
  }
}
