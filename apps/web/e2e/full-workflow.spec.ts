import assert from "node:assert/strict";
import { expect, test } from "@playwright/test";

test("full OSS Contributor AI end-to-end journey with live Next.js + FastAPI + migrated DB", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/");

  // The public homepage is crawlable marketing content; the application lives behind login.
  await expect(page.getByRole("heading", { name: /Find meaningful work/i })).toBeVisible();
  await expect(page.getByRole("link", { name: /Get started with GitHub/i })).toHaveAttribute("href", "/dashboard");
  await page.getByRole("link", { name: /Get started with GitHub/i }).click();
  await expect(page.getByRole("heading", { name: "Connect your GitHub account" })).toBeVisible();
  await page.getByRole("link", { name: "Continue with GitHub" }).click();
  await expect(page).toHaveURL(/\/dashboard$/);
  await expect(page.getByRole("heading", { name: "Workspace setup" })).toBeVisible();
  await expect(page.getByText("Setup incomplete")).toBeVisible();

  // Complete setup step 2 through the real API. The provider HTTP transport is
  // deterministic and local to this E2E process; no external model is contacted.
  const apiBase = process.env.E2E_API_URL;
  assert.ok(apiBase, "E2E_API_URL must be configured by run-e2e.mjs");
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
    if (!validated.ok) return { provider: provider.status, validated: validated.status, detail: await validated.text() };
    const agent = await fetch(baseUrl + "/api/v1/ai/agents/research", {
      method: "PUT",
      credentials: "include",
      headers,
      body: JSON.stringify({
        enabled: true,
        provider: "openrouter",
        model: "e2e/mock-model",
        instructions: "Use only supplied E2E context.",
        allowed_tools: ["github.read", "issue.search", "repository.inspect"],
        context_budget: 16000,
        max_output_tokens: 2048,
        max_wall_seconds: 60,
        max_cost_usd: 1,
        fallback_enabled: false,
      }),
    });
    if (!agent.ok) return { provider: provider.status, validated: validated.status, agent: agent.status, detail: await agent.text() };
    const tested = await fetch(baseUrl + "/api/v1/ai/agents/research/test-run", {
      method: "POST",
      credentials: "include",
      headers,
    });
    return { provider: provider.status, validated: validated.status, agent: agent.status, tested: tested.status, detail: tested.ok ? "" : await tested.text() };
  }, apiBase);
  assert.deepEqual(setupStatuses, {
    provider: 200,
    validated: 200,
    agent: 200,
    tested: 200,
    detail: "",
  });
  await page.getByRole("button", { name: "Check setup again" }).click();
  await expect(page.getByText("Setup complete")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Find your next contribution" })).toBeVisible();
  await expect(page.getByText("@e2e-user")).toBeVisible();

  // Confirm the readiness route remains distinct from the API proxy.
  const sbxHealth = await page.request.get("/vercel-sandbox/health");
  assert.equal(sbxHealth.status(), 503);
  const sbxJson = (await sbxHealth.json()) as { detail?: string };
  assert.match(sbxJson.detail ?? "", /SANDBOX_RUNNER_TOKEN/i);

  // Search open issues
  await page.getByRole("tab", { name: "Open issues" }).click();
  await page.locator("#discovery-query").fill("empty query");
  await page.getByRole("button", { name: "Search GitHub" }).click();
  await expect(page.getByText("Handle empty query strings safely")).toBeVisible();

  // Save opportunity & inspect repository context
  await page.getByRole("button", { name: "Save opportunity" }).first().click();
  await expect(page.getByLabel("Saved opportunity").first()).toBeVisible();

  await page.getByRole("button", { name: "Inspect context" }).first().click();
  await expect(
    page.getByRole("heading", { name: "Repository inspection & security findings" }),
  ).toBeVisible();
  await expect(page.getByText("Untrusted content boundary:")).toBeVisible();

  // Verify untrusted XSS payload in README does not execute
  await page.getByRole("tab", { name: /Repo map & docs/i }).click();
  const xssState = await page.evaluate(() =>
    Boolean((window as unknown as { __xssFired?: boolean }).__xssFired),
  );
  assert.equal(xssState, false);

  // Create bounded Stage 4 task
  await page.locator("#task-title-input").fill("Handle empty string edge case");
  await page.locator("#task-paths-input").fill("src/index.ts");
  await page.getByRole("button", { name: "Create bounded task" }).click();
  await expect(page.getByText("Handle empty string edge case").first()).toBeVisible();

  // Generate AI plan
  await page.getByRole("button", { name: "Generate AI plan" }).click();
  await expect(page.locator(".commit-pill").getByText(/State:\s*awaiting_execution/i)).toBeVisible();

  // Execute in isolated coding agent runner
  await page.getByRole("button", { name: "Run coding agent" }).click();
  await expect(page.locator(".commit-pill").getByText(/State:\s*validating/i)).toBeVisible();

  // Run Stage 5 validation via Vercel Sandbox protocol
  await page.getByRole("button", { name: "Run Stage 5 validation" }).click();
  await expect(page.locator(".commit-pill").getByText(/State:\s*awaiting_review/i)).toBeVisible();
  await expect(page.getByText(/Stage 5 validation report:\s*passed/i)).toBeVisible();
  await expect(page.getByText(/Workspace cleanup verified:\s*yes/i)).toBeVisible();

  // Explicit human approval
  await page.getByRole("button", { name: "Approve exact patch" }).click();
  await expect(page.locator(".commit-pill").getByText(/State:\s*approved/i)).toBeVisible();

  // Open and sync a draft PR using only this E2E user's OAuth identity.
  await page.getByLabel(/Confirm opening draft PR on GitHub/i).check();
  await page.getByRole("button", { name: "Open draft pull request" }).click();
  await expect(page.getByRole("heading", { name: /Stage 7 · Pull Request #77/i })).toBeVisible();

  await page.getByRole("button", { name: "Sync PR & CI status" }).click();
  await expect(page.getByLabel("Submitted draft pull request").getByText(/merged/i).first()).toBeVisible();

  // Verify OperationsPanel renders Sandbox quota card & keyboard focus works
  await page.getByRole("button", { name: "Refresh metrics & jobs" }).click();
  await expect(page.getByLabel("Sandbox provider and free-tier quota")).toBeVisible();
  await expect(page.getByText(/Isolated sandbox \(vercel\)/i)).toBeVisible();
  await page.keyboard.press("Tab");
  const hasActiveElement = await page.evaluate(() => Boolean(document.activeElement && document.activeElement !== document.body));
  assert.equal(hasActiveElement, true);

  // Responsive mobile layout check (zero horizontal scroll overflow)
  await page.setViewportSize({ width: 375, height: 812 });
  const hasHorizontalOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 4,
  );
  assert.equal(hasHorizontalOverflow, false);

  assert.deepEqual(pageErrors, []);
  assert.deepEqual(consoleErrors, []);
});
