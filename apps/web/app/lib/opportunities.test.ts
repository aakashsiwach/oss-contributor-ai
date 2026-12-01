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

test("repositoryToOpportunityRequest and issueToOpportunityRequest map discovery items accurately", () => {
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

  assert.equal(repoPayload.opportunity_type, "repository");
  assert.equal(repoPayload.github_id, 101);
  assert.equal(repoPayload.title, "tiangolo/fastapi");
  assert.equal(repoPayload.repository_full_name, "tiangolo/fastapi");
  assert.equal(repoPayload.stargazers_count, 80000);
  assert.equal(repoPayload.issue_number, null);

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

  assert.equal(issuePayload.opportunity_type, "issue");
  assert.equal(issuePayload.github_id, 5001);
  assert.equal(issuePayload.repository_full_name, "example/repo");
  assert.equal(issuePayload.issue_number, 12);
  assert.deepEqual(issuePayload.labels, ["good first issue", "help wanted"]);
});

test("normalizeSavedOpportunity and normalizeSavedOpportunityList validate and normalize payloads", () => {
  const normalized = normalizeSavedOpportunityList({
    total_count: 1,
    items: [
      {
        id: 42,
        opportunity_type: "issue",
        github_id: 5001,
        title: "Improve API error handling",
        repository_full_name: "example/repo",
        html_url: "https://github.com/example/repo/issues/12",
        labels: ["good first issue", 123, ""],
        comments: 3,
        issue_number: 12,
        updated_at: "2026-12-01T09:00:00Z",
        saved_at: "2026-12-01T11:00:00Z",
      },
    ],
  });

  assert.equal(normalized.total_count, 1);
  assert.equal(normalized.items[0].id, "42");
  assert.deepEqual(normalized.items[0].labels, ["good first issue"]);

  assert.throws(() =>
    normalizeSavedOpportunity({
      id: "1",
      opportunity_type: "pull_request",
      github_id: 1,
      title: "Bad type",
      repository_full_name: "a/b",
      html_url: "https://github.com/a/b",
    }),
  );

  assert.throws(() =>
    normalizeSavedOpportunity({
      id: "1",
      opportunity_type: "repository",
      github_id: 1,
      title: "Unsafe URL",
      repository_full_name: "a/b",
      html_url: "javascript:alert(1)",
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
      stargazers_count: 80000,
      issue_number: null,
      labels: [],
      comments: null,
      updated_at: "2026-12-01T10:00:00Z",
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
      comments: 2,
      updated_at: "2026-12-01T10:00:00Z",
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
