import assert from "node:assert/strict";
import test from "node:test";
import {
  buildSearchUrl,
  buildStructuredSearchSpec,
  composeDiscoveryQuery,
  computeMaxPage,
  countActiveFilters,
  DEFAULT_DISCOVERY_FILTERS,
  extractErrorMessage,
  extractRepoFullName,
  formatUpdatedDate,
  hasActiveFilters,
  isSafeHttpUrl,
  sanitizeLabelFilter,
  validateSearchQuery,
} from "./discovery";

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

test("composeDiscoveryQuery composes repository filters and replaces conflicting qualifiers", () => {
  const composed = composeDiscoveryQuery("language:python stars:>100 fastapi", "repositories", {
    ...DEFAULT_DISCOVERY_FILTERS,
    language: "typescript",
    minStars: "500",
    goodFirstIssuesOnly: true,
    helpWantedOnly: true,
  });

  assert.equal(
    composed,
    "fastapi language:typescript stars:>=500 good-first-issues:>0 help-wanted-issues:>0",
  );
});

test("composeDiscoveryQuery composes issue label filters without duplicates and quotes multi-word labels", () => {
  const composed = composeDiscoveryQuery("api timeout label:bug", "issues", {
    ...DEFAULT_DISCOVERY_FILTERS,
    language: "python",
    labels: ["good first issue", "help wanted", "bug"],
    customLabel: ' "docs & tests" ',
  });

  assert.equal(
    composed,
    'api timeout label:bug language:python label:"good first issue" label:"help wanted" label:"docs & tests"',
  );

  const filterOnly = composeDiscoveryQuery("", "issues", {
    ...DEFAULT_DISCOVERY_FILTERS,
    language: "go",
    labels: ["good first issue"],
  });
  assert.equal(filterOnly, 'language:go label:"good first issue"');
});

test("sanitizeLabelFilter, countActiveFilters, and hasActiveFilters track mode-specific filters", () => {
  assert.equal(sanitizeLabelFilter('  "help\nwanted"  '), "helpwanted");

  const filters = {
    ...DEFAULT_DISCOVERY_FILTERS,
    language: "rust",
    minStars: "1000",
    topic: "cli",
    excludeArchived: true,
    goodFirstIssuesOnly: true,
    labels: ["good first issue", "help wanted"],
    customLabel: "bug",
    repo: "tiangolo/fastapi",
    noAssignee: true,
  };

  assert.equal(countActiveFilters(filters, "repositories"), 5);
  assert.equal(countActiveFilters(filters, "issues"), 6);
  assert.equal(hasActiveFilters(DEFAULT_DISCOVERY_FILTERS, "issues"), false);
  assert.equal(hasActiveFilters(filters, "issues"), true);
});

test("buildSearchUrl and buildStructuredSearchSpec encode backend filter params and validate constraints", () => {
  const repoSpec = buildStructuredSearchSpec("language:python stars:>100 web", "repositories", {
    ...DEFAULT_DISCOVERY_FILTERS,
    language: "typescript",
    minStars: "500",
    topic: "FastAPI",
    excludeArchived: true,
  });
  assert.equal(repoSpec.valid, true);
  if (repoSpec.valid) {
    const url = buildSearchUrl("http://localhost:8000", {
      ...repoSpec.spec,
      mode: "repositories",
      page: 1,
      perPage: 10,
      sort: "stars",
      order: "desc",
    });
    assert.equal(
      url,
      "http://localhost:8000/api/v1/github/repositories?q=web&per_page=10&page=1&sort=stars&order=desc&language=typescript&topic=fastapi&min_stars=500&exclude_archived=true",
    );
  }

  const issueSpec = buildStructuredSearchSpec("", "issues", {
    ...DEFAULT_DISCOVERY_FILTERS,
    language: "python",
    labels: ["good first issue", "bug"],
    repo: "tiangolo/fastapi",
    noAssignee: true,
  });
  assert.equal(issueSpec.valid, true);
  if (issueSpec.valid) {
    const url = buildSearchUrl("http://localhost:8000", {
      ...issueSpec.spec,
      mode: "issues",
      page: 1,
      perPage: 10,
      sort: "updated",
      order: "desc",
    });
    assert.equal(
      url,
      "http://localhost:8000/api/v1/github/issues?q=is%3Aopen&per_page=10&page=1&sort=updated&order=desc&language=python&label=good+first+issue&label=bug&repo=tiangolo%2Ffastapi&no_assignee=true",
    );
  }

  const badTopic = buildStructuredSearchSpec("fastapi", "repositories", {
    ...DEFAULT_DISCOVERY_FILTERS,
    topic: "bad topic!",
  });
  assert.equal(badTopic.valid, false);

  const badRepo = buildStructuredSearchSpec("bug", "issues", {
    ...DEFAULT_DISCOVERY_FILTERS,
    repo: "not-a-valid-repo",
  });
  assert.equal(badRepo.valid, false);

  const tooManyLabels = buildStructuredSearchSpec("bug", "issues", {
    ...DEFAULT_DISCOVERY_FILTERS,
    labels: ["a", "b", "c", "d", "e"],
    customLabel: "f",
  });
  assert.equal(tooManyLabels.valid, false);
});
