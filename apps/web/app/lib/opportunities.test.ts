import assert from "node:assert/strict";
import test from "node:test";
import {
  filterSavedOpportunities,
  findSavedOpportunityMatch,
  getOpportunityKey,
  issueToOpportunityRequest,
  normalizeSavedOpportunity,
  normalizeSavedOpportunityList,
  repositoryToOpportunityRequest,
  type SavedOpportunity,
} from "./opportunities";

test("repositoryToOpportunityRequest and issueToOpportunityRequest match the backend POST contract", () => {
  const repoPayload = repositoryToOpportunityRequest({
    id: 101,
    full_name: "tiangolo/fastapi",
    description: "FastAPI framework",
    html_url: "https://github.com/tiangolo/fastapi",
    language: "Python",
    stargazers_count: 80000,
    open_issues_count: 42,
    updated_at: "2026-12-01T10:00:00Z",
  });

  assert.deepEqual(repoPayload, {
    opportunity_type: "repository",
    github_id: 101,
    github_url: "https://github.com/tiangolo/fastapi",
    title: "tiangolo/fastapi",
    description: "FastAPI framework",
    language: "Python",
    labels: [],
  });
  assert.equal("repository_full_name" in repoPayload, false);
  assert.equal("stargazers_count" in repoPayload, false);

  const issuePayload = issueToOpportunityRequest({
    id: 5001,
    number: 12,
    title: "Improve API error handling",
    html_url: "https://github.com/example/repo/issues/12",
    state: "open",
    repository_url: "https://api.github.com/repos/example/repo",
    labels: ["good first issue", "help wanted"],
    comments: 3,
    updated_at: "2026-12-01T09:00:00Z",
  });

  assert.deepEqual(issuePayload, {
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    labels: ["good first issue", "help wanted"],
    state: "open",
  });
  assert.equal("repository_full_name" in issuePayload, false);
  assert.equal("issue_number" in issuePayload, false);
});

test("normalizer consumes the backend OpportunityResponse and created_at timestamp", () => {
  const normalized = normalizeSavedOpportunityList({
    total_count: 1,
    page: 1,
    per_page: 20,
    items: [
      {
        id: "3f1c2d9e-7c1b-4d3a-9a51-0e6c2f1b8a77",
        opportunity_type: "issue",
        github_id: 5001,
        github_url: "https://github.com/example/repo/issues/12",
        title: "Improve API error handling",
        repository_full_name: "example/repo",
        issue_number: 12,
        description: null,
        language: null,
        labels: ["good first issue", 123, ""],
        state: "open",
        created_at: "2026-12-01T11:00:00Z",
        updated_at: "2026-12-01T11:00:00Z",
      },
    ],
  });

  assert.equal(normalized.total_count, 1);
  assert.equal(normalized.items[0].id, "3f1c2d9e-7c1b-4d3a-9a51-0e6c2f1b8a77");
  assert.equal(normalized.items[0].html_url, "https://github.com/example/repo/issues/12");
  assert.equal(normalized.items[0].saved_at, "2026-12-01T11:00:00Z");
  assert.equal(normalized.items[0].updated_at, null);
  assert.deepEqual(normalized.items[0].labels, ["good first issue"]);

  assert.throws(() =>
    normalizeSavedOpportunity({
      id: "1",
      opportunity_type: "pull_request",
      github_id: 1,
      title: "Bad type",
      repository_full_name: "a/b",
      github_url: "https://github.com/a/b",
      created_at: "2026-12-01T11:00:00Z",
    }),
  );

  assert.throws(() =>
    normalizeSavedOpportunity({
      id: "1",
      opportunity_type: "repository",
      github_id: 1,
      title: "Unsafe URL",
      repository_full_name: "a/b",
      github_url: "javascript:alert(1)",
      created_at: "2026-12-01T11:00:00Z",
    }),
  );
});

test("duplicate matching and type filtering distinguish repositories and issues", () => {
  const saved: SavedOpportunity[] = [
    {
      id: "opp-1",
      opportunity_type: "repository",
      github_id: 101,
      title: "tiangolo/fastapi",
      repository_full_name: "tiangolo/fastapi",
      html_url: "https://github.com/tiangolo/fastapi",
      description: "FastAPI",
      language: "Python",
      stargazers_count: null,
      issue_number: null,
      labels: [],
      comments: null,
      updated_at: null,
      saved_at: "2026-12-01T12:00:00Z",
    },
    {
      id: "opp-2",
      opportunity_type: "issue",
      github_id: 101,
      title: "Fix docs typo",
      repository_full_name: "tiangolo/fastapi",
      html_url: "https://github.com/tiangolo/fastapi/issues/1",
      description: null,
      language: null,
      stargazers_count: null,
      issue_number: 1,
      labels: ["good first issue"],
      comments: null,
      updated_at: null,
      saved_at: "2026-12-01T12:05:00Z",
    },
  ];

  assert.equal(getOpportunityKey("repository", 101), "repository:101");
  assert.equal(findSavedOpportunityMatch(saved, "repository", 101)?.id, "opp-1");
  assert.equal(findSavedOpportunityMatch(saved, "issue", 101)?.id, "opp-2");
  assert.equal(filterSavedOpportunities(saved, "all").length, 2);
  assert.equal(filterSavedOpportunities(saved, "repository").length, 1);
  assert.equal(filterSavedOpportunities(saved, "issue").length, 1);
});
