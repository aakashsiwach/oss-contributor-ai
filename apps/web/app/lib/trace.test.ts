import assert from "node:assert/strict";
import test from "node:test";
import { formatActor, isNoOpTransition, readableError, recentItems } from "./trace";

test("actors render as you / @login / service names, never raw user UUIDs", () => {
  const uuid = "user:55e874e3-1111-2222-3333-444455556666";
  assert.equal(formatActor({ actor: uuid, actor_login: "aakashsiwach" }, "AakashSiwach"), "you");
  assert.equal(formatActor({ actor: uuid, actor_login: "octocat" }, "aakashsiwach"), "@octocat");
  assert.equal(formatActor({ actor: uuid }), "a workspace user");
  assert.equal(formatActor({ actor: "contribution-orchestrator" }), "Workflow orchestrator");
  assert.equal(formatActor({ actor: "system" }), "System");
  assert.equal(formatActor({ actor: "pr_status-sync" }), "Pr status sync");
});

test("no-op transitions are detected", () => {
  assert.equal(isNoOpTransition({ from_state: "planning", to_state: "planning" }), true);
  assert.equal(isNoOpTransition({ from_state: "planning", to_state: "executing" }), false);
  assert.equal(isNoOpTransition({ from_state: null, to_state: "created" }), false);
});

test("invalid state transition errors become a readable sentence with the raw text kept", () => {
  const raw = "409: Invalid task state transition from 'failed' to 'executing'";
  const readable = readableError(raw);
  assert.ok(readable);
  assert.match(readable.message, /already failed, so it could not move to executing/);
  assert.match(readable.message, /Retry from failed stage/);
  assert.equal(readable.raw, raw);
});

test("other coded errors are mapped and plain messages pass through unchanged", () => {
  assert.match(readableError("503: Distributed rate limiting is temporarily unavailable.")!.message, /rate limit/i);
  assert.match(readableError("502: Bad gateway")!.message, /temporarily unavailable/);
  assert.match(readableError("401: Not authenticated")!.message, /Sign in again/);
  assert.deepEqual(readableError("Model returned an empty patch."), { message: "Model returned an empty patch.", raw: null });
  assert.equal(readableError("   "), null);
  assert.equal(readableError(null), null);
});

test("recentItems shows the latest page unless expanded", () => {
  const items = Array.from({ length: 43 }, (_, index) => index);
  assert.deepEqual(recentItems(items, false), [33, 34, 35, 36, 37, 38, 39, 40, 41, 42]);
  assert.equal(recentItems(items, true).length, 43);
  assert.deepEqual(recentItems([1, 2], false), [1, 2]);
});

test("session re-check backoff grows and is capped", async () => {
  const { authRetryDelayMs } = await import("./auth");
  assert.deepEqual([0, 1, 2, 3, 4, 10].map(authRetryDelayMs), [2000, 4000, 8000, 16000, 30000, 30000]);
});
