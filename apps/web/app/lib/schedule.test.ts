import assert from "node:assert/strict";
import test from "node:test";
import { describeCron, formatCpuTime, jobStatusLabel } from "./schedule";

test("cron expressions are described in plain words with the viewer's local time", () => {
  assert.equal(describeCron("0 9 * * *", "Asia/Kolkata"), "Daily at 09:00 UTC (14:30 IST)");
  assert.equal(describeCron("0 9 * * *", "UTC"), "Daily at 09:00 UTC");
  assert.equal(describeCron("30 6 * * 1", "UTC"), "Every Monday at 06:30 UTC");
  assert.equal(describeCron("0 9 * * 1-5", "UTC"), "Weekdays at 09:00 UTC");
  assert.equal(describeCron("0 3 1 * *", "UTC"), "Monthly on day 1 at 03:00 UTC");
  assert.equal(describeCron("*/15 * * * *"), "Every 15 minutes");
  assert.equal(describeCron("5 * * * *"), "Hourly at 05 minutes past the hour");
  // Anything else is shown verbatim rather than misdescribed.
  assert.equal(describeCron("0 9 * 1 *"), "0 9 * 1 *");
  assert.equal(describeCron("not a cron"), "not a cron");
});

test("CPU budgets are shown in hours, minutes or seconds", () => {
  assert.equal(formatCpuTime(0), "0 h");
  assert.equal(formatCpuTime(14_400_000), "4 h");
  assert.equal(formatCpuTime(12_000), "12 s");
  assert.equal(formatCpuTime(210_000), "3.5 min");
  assert.equal(formatCpuTime(5_400_000), "1.5 h");
});

test("job status wording does not imply the contribution succeeded", () => {
  assert.equal(jobStatusLabel("succeeded"), "ran");
  assert.equal(jobStatusLabel("dead_letter"), "gave up after retries");
  assert.equal(jobStatusLabel("queued"), "queued");
});
