import assert from "node:assert/strict";
import test from "node:test";
import { WORKSPACE_TABS, nextTabForKey, panelId, resolveWorkspaceTab, tabId } from "./workspace-tabs";

test("workspace sections include separate GitHub and AI areas", () => {
  assert.deepEqual(
    WORKSPACE_TABS.map((tab) => tab.label),
    ["GitHub", "Repositories", "Discover", "Activity", "Saved", "Contexts", "Tasks & PRs", "Builds & Quality", "Agents", "Usage", "Settings"],
  );
});

test("hashes deep-link to tabs, including legacy section names", () => {
  assert.equal(resolveWorkspaceTab("#tasks"), "tasks");
  assert.equal(resolveWorkspaceTab("tasks"), "tasks");
  assert.equal(resolveWorkspaceTab("#TASKS"), "tasks");
  assert.equal(resolveWorkspaceTab("#operations"), "settings");
  assert.equal(resolveWorkspaceTab("#ai-agents"), "agents");
  assert.equal(resolveWorkspaceTab("#agent-usage"), "usage");
  assert.equal(resolveWorkspaceTab("#overview"), "discover");
  assert.equal(resolveWorkspaceTab("#nope"), null);
  assert.equal(resolveWorkspaceTab(""), null);
  assert.equal(resolveWorkspaceTab(null), null);
});

test("arrow, Home and End keys move between tabs with wrap-around", () => {
  assert.equal(nextTabForKey("discover", "ArrowRight"), "activity");
  assert.equal(nextTabForKey("github", "ArrowLeft"), "settings");
  assert.equal(nextTabForKey("settings", "ArrowRight"), "github");
  assert.equal(nextTabForKey("tasks", "Home"), "github");
  assert.equal(nextTabForKey("tasks", "End"), "settings");
  assert.equal(nextTabForKey("tasks", "Enter"), null);
});

test("tab and panel ids pair up for aria-controls/aria-labelledby", () => {
  assert.equal(tabId("tasks"), "workspace-tab-tasks");
  assert.equal(panelId("tasks"), "workspace-panel-tasks");
});
