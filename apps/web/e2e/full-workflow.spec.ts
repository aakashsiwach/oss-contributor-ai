import assert from "node:assert/strict";
import { expect, test } from "@playwright/test";

test("setup-to-PR journey executes all eight durable contribution stages", async ({ page }) => {
  // The durable worker runs multiple bounded stages; the workflow completion poll
  // below already allows 180 seconds, so the enclosing test must not stop at 60s.
  test.setTimeout(240_000);

  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  const apiBase = process.env.E2E_API_URL;
  const mockBase = process.env.E2E_MOCK_URL;
  assert.ok(apiBase, "E2E_API_URL must be configured by run-e2e.mjs");
  assert.ok(mockBase, "E2E_MOCK_URL must be configured by run-e2e.mjs");

  page.on("console", (msg) => {
    // The signed-out session probe (/auth/session) answers 200, so an anonymous
    // visit must not log any console error.
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(err.message));
  // Opt-in review screenshots: E2E_SCREENSHOT_DIR=<dir> node e2e/run-e2e.mjs
  const screenshotDir = process.env.E2E_SCREENSHOT_DIR;
  const shot = async (name: string) => {
    if (screenshotDir) await page.screenshot({ path: `${screenshotDir}/${name}.png`, fullPage: true });
  };

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/");

  await expect(page).toHaveTitle(/AI Open-Source Contribution Platform/);
  await expect(page.locator('script[type="application/ld+json"]')).toHaveCount(1);
  await expect(page.getByRole("heading", { name: /Find meaningful work/i })).toBeVisible();
  await page.getByRole("link", { name: /Get started with GitHub/i }).click();
  await expect(page.getByRole("heading", { name: "Connect your GitHub account" })).toBeVisible();
  await shot("signed-out-gate");
  await page.getByRole("link", { name: "Continue with GitHub" }).click();
  await expect(page).toHaveURL(new RegExp("/dashboard$"));
  await expect(page.getByRole("heading", { name: "Workspace setup" })).toBeVisible();
  await expect(page.getByText("Workspace ready")).toBeVisible();
  // No provider, agent profile, or repository write scope is configured yet.
  // The authenticated user can already reach deterministic discovery.
  await expect(page.locator(".workspace-navigation")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Find your next contribution" })).toBeVisible();

  // Initial sign-in requests identity access only. Write scope is requested only
  // when the user chooses a contribution action that needs GitHub writes.
  await expect(page.getByRole("button", { name: "Grant GitHub write permission" })).toBeVisible();
  await page.getByRole("button", { name: "Grant GitHub write permission" }).click();
  await expect(page).toHaveURL(new RegExp("/dashboard$"));
  await expect(page.getByRole("button", { name: "Grant GitHub write permission" })).toHaveCount(0);

  // AI setup is optional; the CTA opens provider and agent configuration without blocking the workspace.
  await page.getByRole("button", { name: "Configure optional AI assistance" }).click();
  await expect(page.getByRole("heading", { name: "AI Agents & Models" })).toBeInViewport();
  await expect(page.getByRole("button", { name: "Save & test connection" })).toBeVisible();

  // Configure and validate the provider and Coding profile through the real API.
  const setupStatuses = await page.evaluate(async (baseUrl: string) => {
    const headers = {
      "Content-Type": "application/json",
      "X-Requested-With": "oss-contributor-ai",
    };
    const provider = await fetch(baseUrl + "/api/v1/ai/providers/openrouter", {
      method: "PUT",
      credentials: "include",
      headers,
      body: JSON.stringify({
        provider: "openrouter",
        api_key: "e2e-openrouter-key",
        selected_model: "e2e/mock-model",
        priority: 1,
        enabled: true,
      }),
    });
    if (!provider.ok) return { provider: provider.status, detail: await provider.text() };
    const validated = await fetch(baseUrl + "/api/v1/ai/providers/openrouter/validate", {
      method: "POST",
      credentials: "include",
      headers,
    });
    if (!validated.ok) {
      return { provider: provider.status, validated: validated.status, detail: await validated.text() };
    }
    const profiles = await fetch(baseUrl + "/api/v1/ai/agents", {
      credentials: "include",
    });
    if (!profiles.ok) {
      return { provider: provider.status, validated: validated.status, profiles: profiles.status };
    }
    const profileData = await profiles.json();
    const coding = profileData.items.find((item: { role: string }) => item.role === "coding");
    if (
      !coding ||
      !coding.enabled ||
      coding.provider !== "openrouter" ||
      coding.model !== "e2e/mock-model" ||
      !coding.allowed_tools.includes("repository.read") ||
      !coding.allowed_tools.includes("sandbox.write")
    ) {
      return { provider: provider.status, validated: validated.status, profiles: 500, detail: "Default Coding profile was not provisioned." };
    }
    if (coding.autonomy_policy !== "review_before_submit") {
      return { provider: provider.status, validated: validated.status, profiles: 500, detail: "Autonomous submission must be opt-in." };
    }
    // This journey runs unattended, so opt in to autonomous submission explicitly.
    const optedIn = await fetch(baseUrl + "/api/v1/ai/agents/coding", {
      method: "PUT",
      credentials: "include",
      headers,
      body: JSON.stringify({
        enabled: coding.enabled,
        provider: coding.provider,
        model: coding.model,
        instructions: coding.instructions,
        allowed_tools: coding.allowed_tools,
        context_budget: coding.context_budget,
        max_output_tokens: coding.max_output_tokens,
        max_wall_seconds: coding.max_wall_seconds,
        max_cost_usd: coding.max_cost_usd,
        fallback_enabled: coding.fallback_enabled,
        autonomy_policy: "autonomous_pr_submission",
      }),
    });
    if (!optedIn.ok) {
      return { provider: provider.status, validated: validated.status, profiles: optedIn.status, detail: await optedIn.text() };
    }
    const tested = await fetch(baseUrl + "/api/v1/ai/agents/coding/test-run", {
      method: "POST",
      credentials: "include",
      headers,
    });
    return {
      provider: provider.status,
      validated: validated.status,
      profiles: profiles.status,
      coding_enabled: coding.enabled,
      tested: tested.status,
      detail: tested.ok ? "" : await tested.text(),
    };
  }, apiBase);
  assert.deepEqual(setupStatuses, {
    provider: 200,
    validated: 200,
    profiles: 200,
    coding_enabled: true,
    tested: 200,
    detail: "",
  });

  await page.getByRole("button", { name: "Check optional AI status" }).click();
  // GitHub sign-in already unlocked the workspace. The optional agent workflow
  // starts only after provider validation, agent test, and GitHub write access.
  await expect(page.locator(".autonomous-activation-notice")).toBeVisible();
  await expect(page.locator(".autonomous-activation-notice")).toContainText(/AI-assisted discovery is queued|AI-assisted discovery is running|AI-assisted discovery status/);

  // Completed onboarding must leave the main workspace available immediately.
  await expect(page.locator(".setup-checklist-slot")).toBeVisible();
  await expect(page.locator(".dashboard-welcome")).toHaveCount(0);
  await expect(page.locator(".workspace-navigation")).toBeVisible();
  await expect(page.locator(".dashboard-topbar")).toContainText("@e2e-user");
  // Configuring AI opened the Agents tab; return to discovery.
  await page.getByRole("tab", { name: "Discover", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Find your next contribution" })).toBeVisible();
  await expect(page.getByText("@e2e-user").first()).toBeVisible();
  await expect(page.locator('link[rel="icon"]').first()).toHaveAttribute("href", /icon\.svg/);

  const sandboxHealth = await page.request.get("/vercel-sandbox/health", {
    headers: { Authorization: "Bearer e2e-sandbox-token" },
  });
  expect(sandboxHealth.status()).toBe(200);
  const sandboxHealthBody = await sandboxHealth.json();
  expect(sandboxHealthBody.provider).toBe("vercel-sandbox");
  expect(sandboxHealthBody.status).toBe("degraded");
  expect(sandboxHealthBody.credentials_configured).toBe(false);

  // Browse the opportunity feed, but do not save, select, or start a task
  // manually. Setup completion must drive the contribution workflow.
  // Discover is one surface with an AI-ranked / GitHub search mode toggle.
  await expect(page.getByRole("tab", { name: "Discover", exact: true })).toHaveAttribute("aria-selected", "true");
  await page.getByRole("button", { name: "GitHub search", exact: true }).click();
  await page.getByRole("tab", { name: "Open issues" }).click();
  await page.locator("#discovery-query").fill("empty query");
  await page.getByRole("button", { name: "Search GitHub" }).click();
  await expect(page.locator("#workspace-panel-discover .results-list").getByRole("link", { name: "Handle empty query strings safely" })).toBeVisible();
  await shot("discover");
  // The initial scan and best-candidate handoff must create the contribution
  // task automatically. No issue selection or Start contribution click is used.

  let task: { id: string; title: string } | undefined;
  await expect
    .poll(
      async () => {
        const response = await page.request.get(apiBase + "/api/v1/tasks?per_page=100");
        if (!response.ok()) return false;
        const taskList = (await response.json()) as {
          items: Array<{ id: string; title: string; issue_number?: number | null }>;
        };
        task = taskList.items.find((item) => item.issue_number === 42);
        return Boolean(task);
      },
      { timeout: 180_000, intervals: [500, 1000, 2000, 3000] },
    )
    .toBe(true);
  assert.ok(task, "setup-triggered discovery should hand off the best qualified issue automatically");
  // The task list belongs to the Build section; select it before asserting its
  // dashboard details and live workflow visualization.
  const tasksTab = page.getByRole("tab", { name: "Tasks & PRs", exact: true });
  await tasksTab.click();
  await expect(tasksTab).toHaveAttribute("aria-selected", "true");
  await expect(page).toHaveURL(/#tasks$/);
  const contributionTasks = page.getByRole("list", { name: "Contribution tasks" });
  await expect(contributionTasks).toContainText(task.title);
  // Automatic handoff creates the task; selecting its row only opens the details.
  await contributionTasks.getByRole("button", { name: new RegExp(task.title) }).click();
  await expect(page.locator(".task-detail-card")).toContainText(task.title);

  // The worker—not a user action—must progress the durable workflow through all
  // eight stages. The authenticated dashboard also drains its own queue as a fallback.
  await expect
    .poll(
      async () => {
        const response = await page.request.get(
          apiBase + `/api/v1/tasks/${task!.id}/workflow`,
        );
        if (!response.ok()) return "not-ready";
        const workflow = (await response.json()) as { status: string };
        return workflow.status;
      },
      { timeout: 180_000, intervals: [500, 1000, 2000, 3000] },
    )
    .toBe("completed");

  const taskListResponse = await page.request.get(apiBase + "/api/v1/tasks?per_page=100");
  assert.equal(taskListResponse.status(), 200);
  const taskList = (await taskListResponse.json()) as {
    items: Array<{ id: string; title: string }>;
  };
  assert.ok(taskList.items.some((item) => item.id === task!.id));

  // The dashboard's repository pipeline must reconcile the same persisted
  // stage records, not just the separate task-workspace progress component.
  await expect(page.locator(".activity-center .neural-stage-canvas .neural-stage-node.succeeded")).toHaveCount(8, {
    timeout: 30_000,
  });
  await expect(page.locator(".activity-center .neural-progress-copy")).toContainText("8 / 8 stages completed");

  const workflowResponse = await page.request.get(
    apiBase + `/api/v1/tasks/${task.id}/workflow`,
  );
  assert.equal(workflowResponse.status(), 200);
  const workflow = (await workflowResponse.json()) as {
    status: string;
    autonomy_policy: string;
    stage_runs: Array<{
      stage_name: string;
      status: string;
      output_data: Record<string, unknown>;
      evidence: Record<string, unknown>;
    }>;
  };
  assert.equal(workflow.status, "completed");
  assert.equal(workflow.autonomy_policy, "autonomous_pr_submission");
  assert.deepEqual(
    workflow.stage_runs.map((run) => run.stage_name),
    [
      "Discover",
      "Understand",
      "Qualify",
      "Plan",
      "Develop",
      "Test",
      "Submit PR",
      "Track contribution",
    ],
  );
  assert.ok(workflow.stage_runs.every((run) => run.status === "succeeded"));

  const submission = workflow.stage_runs.find((run) => run.stage_name === "Submit PR");
  assert.ok(submission);
  assert.equal(submission.output_data.pr_number, 77);
  assert.equal(submission.output_data.pr_url, "https://github.com/example/demo/pull/77");
  assert.equal(submission.output_data.draft, true);
  assert.equal(submission.output_data.merged, false);
  assert.equal(submission.evidence.auto_merge, false);

  // The mock simulates a maintainer later merging the PR during Track; the agent
  // itself must never call GitHub's merge endpoint.
  const recordedResponse = await page.request.get(mockBase + "/__e2e__/recorded");
  assert.equal(recordedResponse.status(), 200);
  const recorded = (await recordedResponse.json()) as {
    githubRequests: string[];
    sandboxRequests: string[];
  };
  assert.equal(
    recorded.githubRequests.filter((entry) => entry === "POST /repos/example/demo/pulls").length,
    1,
  );
  assert.equal(recorded.githubRequests.some((entry) => entry.includes("/merge")), false);
  assert.ok(recorded.githubRequests.includes("POST /repos/example/demo/forks"));
  assert.ok(recorded.githubRequests.includes("POST /repos/e2e-user/demo/git/refs"));

  // Verify that the selected task workspace reflects the worker-completed state,
  // not merely that the workflow API has reached a terminal state.
  const durableWorkflowPanel = page.getByLabel("Durable contribution workflow");
  await expect(durableWorkflowPanel).toContainText(/End-to-end workflow · completed/i);
  await expect(durableWorkflowPanel).toContainText(/All eight stages completed/i);
  await expect(durableWorkflowPanel.locator(".workflow-flow-step")).toHaveCount(8);
  await expect(durableWorkflowPanel.locator(".workflow-flow-step.succeeded")).toHaveCount(8);

  // Toasts stay visible on the Tasks tab (not only on Discover).
  await page.getByRole("button", { name: "Sync PR & CI status" }).click();
  await expect(page.locator(".toast-region")).toContainText(/PR #77 synced/);
  await expect(page.locator(".toast-region").getByText(/PR #77 synced/)).toBeVisible();

  // Tabs deep-link through the URL hash and work with the back button. Load a
  // different document first so this is a real page load, not a hash change.
  await page.goto("/");
  await page.goto("/dashboard#tasks");
  await expect(page.getByRole("tab", { name: "Tasks & PRs", exact: true })).toHaveAttribute("aria-selected", "true");
  if (screenshotDir) {
    await expect(page.getByRole("list", { name: "Contribution tasks" })).toBeVisible({ timeout: 30_000 });
    await shot("tasks");
  }
  await expect(page.locator(".task-detail-card")).toBeVisible();
  await page.getByRole("tab", { name: "Activity", exact: true }).click();
  await expect(page).toHaveURL(/#activity$/);
  await expect(page.locator(".activity-center")).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(/#tasks$/);
  await expect(page.getByRole("tab", { name: "Tasks & PRs", exact: true })).toHaveAttribute("aria-selected", "true");
  // Arrow keys move between tabs.
  await page.getByRole("tab", { name: "Tasks & PRs", exact: true }).focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Builds & Quality", exact: true })).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "Agents", exact: true })).toHaveAttribute("aria-selected", "true");

  // Re-checking setup on window focus must not pull the user off the Agents tab.
  await expect(page).toHaveURL(/#agents$/);
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await page.waitForTimeout(1500);
  await expect(page).toHaveURL(/#agents$/);
  await expect(page.getByRole("tab", { name: "Agents", exact: true })).toHaveAttribute("aria-selected", "true");

  // Redis is deliberately unreachable in this run (run-e2e.mjs): the API must keep
  // serving with process-local rate limits and report the degraded backend.
  const readyResponse = await page.request.get(apiBase + "/ready");
  assert.equal(readyResponse.status(), 200);
  const ready = (await readyResponse.json()) as { redis: { status: string; detail: string | null } };
  assert.equal(ready.redis.status, "error");
  assert.match(ready.redis.detail ?? "", /process-local rate limits/);

  // Metrics and sandbox quota live in their own workspace section.
  const settingsTab = page.getByRole("tab", { name: "Settings", exact: true });
  await settingsTab.click();
  await expect(settingsTab).toHaveAttribute("aria-selected", "true");
  const readinessPanel = page.getByLabel("Deployment readiness status");
  await expect(readinessPanel).toContainText(/Redis \/ rate limits/);
  await expect(readinessPanel).toContainText(/REDIS_UNREACHABLE/);
  await page.getByRole("button", { name: "Refresh metrics & jobs" }).click();
  await expect(page.locator(".backend-sync-indicator")).toContainText("Backend synced");
  await expect(page.getByLabel("Sandbox provider and free-tier quota")).toBeVisible();
  await expect(page.getByText(/Isolated sandbox \(vercel\)/i)).toBeVisible();
  await shot("settings");

  await page.keyboard.press("Tab");
  const hasActiveElement = await page.evaluate(() =>
    Boolean(document.activeElement && document.activeElement !== document.body),
  );
  assert.equal(hasActiveElement, true);

  await page.setViewportSize({ width: 375, height: 812 });
  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 4,
  );
  assert.equal(hasHorizontalOverflow, false);

  assert.deepEqual(pageErrors, []);
  assert.deepEqual(consoleErrors, []);

  if (screenshotDir) {
    // "Service unreachable" gate: the session check gets a 503 (after the console
    // assertions above, since the browser logs the failed request).
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.route("**/api/v1/auth/config", (route) =>
      route.fulfill({ status: 503, contentType: "application/json", body: '{"detail":"Service Unavailable"}' }),
    );
    await page.goto("/dashboard");
    await expect(page.getByRole("heading", { name: /We couldn.t reach the workspace service/ })).toBeVisible();
    await shot("service-error-gate");
    await page.unroute("**/api/v1/auth/config");
  }
});
