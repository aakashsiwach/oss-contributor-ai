import assert from "node:assert/strict";
import test from "node:test";
import {
  buildSearchUrl,
  computeMaxPage,
  extractErrorMessage,
  extractRepoFullName,
  formatUpdatedDate,
  isSafeHttpUrl,
  validateSearchQuery,
} from "./discovery.ts";

test("validateSearchQuery trims whitespace and enforces length and character rules", () => {
  assert.deepEqual(validateSearchQuery("  fastapi  "), {
    valid: true,
    query: "fastapi",
  });

  const blank = validateSearchQuery("   ");
  assert.equal(blank.valid, false);

  const tooShort = validateSearchQuery(" a ");
  assert.equal(tooShort.valid, false);

  const tooLong = validateSearchQuery("a".repeat(201));
  assert.equal(tooLong.valid, false);

  const controlChar = validateSearchQuery("python\nfastapi");
  assert.equal(controlChar.valid, false);
});

test("buildSearchUrl constructs normalized API URLs for repositories and issues", () => {
  const url = buildSearchUrl("http://localhost:8000/", {
    mode: "repositories",
    query: "language:python stars:>100",
    page: 2,
    perPage: 20,
    sort: "stars",
    order: "desc",
  });

  assert.equal(
    url,
    "http://localhost:8000/api/v1/github/repositories?q=language%3Apython+stars%3A%3E100&per_page=20&page=2&sort=stars&order=desc",
  );
});

test("computeMaxPage caps pagination at GitHub 1000-result offset limit", () => {
  assert.equal(computeMaxPage(0, 10), 1);
  assert.equal(computeMaxPage(25, 10), 3);
  assert.equal(computeMaxPage(5000, 10), 100);
  assert.equal(computeMaxPage(5000, 30), 34);
});

test("extractErrorMessage handles FastAPI string details, Pydantic arrays, and 429 rate limits", () => {
  assert.deepEqual(
    extractErrorMessage(504, { detail: "GitHub API request timed out. Please try again." }),
    {
      message: "GitHub API request timed out. Please try again.",
      isRateLimit: false,
      retryAfterSeconds: null,
    },
  );

  assert.deepEqual(
    extractErrorMessage(422, { detail: [{ msg: "String should have at least 2 characters" }] }),
    {
      message: "String should have at least 2 characters",
      isRateLimit: false,
      retryAfterSeconds: null,
    },
  );

  assert.deepEqual(extractErrorMessage(429, null, "45"), {
    message: "GitHub API rate limit exceeded. Retry after 45 seconds.",
    isRateLimit: true,
    retryAfterSeconds: 45,
  });

  assert.deepEqual(extractErrorMessage(502, null), {
    message: "Search failed (502).",
    isRateLimit: false,
    retryAfterSeconds: null,
  });
});

test("extractRepoFullName, isSafeHttpUrl, and formatUpdatedDate handle edge cases safely", () => {
  assert.equal(
    extractRepoFullName("https://api.github.com/repos/tiangolo/fastapi"),
    "tiangolo/fastapi",
  );
  assert.equal(extractRepoFullName("custom/source"), "custom/source");

  assert.equal(isSafeHttpUrl("https://github.com/tiangolo/fastapi"), true);
  assert.equal(isSafeHttpUrl("javascript:alert(1)"), false);
  assert.equal(isSafeHttpUrl("not a url"), false);

  assert.equal(formatUpdatedDate(null), "unknown");
  assert.equal(formatUpdatedDate("invalid-date"), "unknown");
  assert.notEqual(formatUpdatedDate("2026-12-01T10:00:00Z"), "unknown");
});
