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

  // Confirm live Next.js App Router serves /vercel-sandbox/health natively (not rewritten by /api/*) and fails closed (503) without SANDBOX_RUNNER_TOKEN
  const sbxHealth = await page.request.get("/vercel-sandbox/health");
  assert.equal(sbxHealth.status(), 503);
  const sbxJson = (await sbxHealth.json()) as { detail?: string };
  assert.match(sbxJson.detail ?? "", /SANDBOX_RUNNER_TOKEN/i);

  await expect(page.getByRole("heading", { name: "Find your next contribution" })).toBeVisible();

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

  // An unowned/anonymous E2E session must not borrow a server-wide GitHub PAT.
  await page.getByLabel(/Confirm opening draft PR on GitHub/i).check();
  const prResponsePromise = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      response.url().includes("/api/v1/tasks/") &&
      response.url().endsWith("/pull-request"),
  );
  await page.getByRole("button", { name: "Open draft pull request" }).click();
  const prResponse = await prResponsePromise;
  assert.equal(prResponse.status(), 503);
  const prError = (await prResponse.json()) as { detail?: string };
  assert.match(prError.detail ?? "", /shared server token is not permitted/i);
  // The browser logs the expected rejected API response as a failed resource load.
  const expected503 = consoleErrors.findIndex((message) =>
    message.includes("status of 503 (Service Unavailable)"),
  );
  if (expected503 >= 0) consoleErrors.splice(expected503, 1);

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
