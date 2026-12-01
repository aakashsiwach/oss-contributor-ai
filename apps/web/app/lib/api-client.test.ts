import assert from "node:assert/strict";
import test from "node:test";
import { ApiClientError, createApiClient, resolveApiBaseUrl } from "./api-client";

test("resolveApiBaseUrl normalizes configured URLs and avoids trailing slashes", () => {
  assert.equal(resolveApiBaseUrl("http://127.0.0.1:8000///"), "http://127.0.0.1:8000");
  assert.equal(resolveApiBaseUrl("  https://api.example.com/  "), "https://api.example.com");
});

test("API client searches repositories and issues and surfaces 429 rate-limit metadata", async () => {
  const calls: { url: string; method?: string }[] = [];
  const client = createApiClient({
    baseUrl: "http://localhost:8000/",
    fetchImpl: async (input, init) => {
      calls.push({ url: String(input), method: init?.method });
      if (String(input).includes("/repositories")) {
        return new Response(
          JSON.stringify({
            total_count: 1,
            page: 1,
            per_page: 10,
            incomplete_results: false,
            items: [
              {
                id: 101,
                full_name: "tiangolo/fastapi",
                description: "FastAPI",
                html_url: "https://github.com/tiangolo/fastapi",
                language: "Python",
                stargazers_count: 80000,
                open_issues_count: 42,
                updated_at: "2026-12-01T10:00:00Z",
              },
            ],
          }),
          { status: 200 },
        );
      }

      return new Response(
        JSON.stringify({ detail: "GitHub API rate limit exceeded. Retry after 30 seconds." }),
        { status: 429, headers: { "Retry-After": "30" } },
      );
    },
  });

  const repos = await client.searchRepositories({
    query: "fastapi",
    page: 1,
    perPage: 10,
    sort: "stars",
    order: "desc",
  });
  assert.equal(repos.items.length, 1);
  assert.equal(
    calls[0].url,
    "http://localhost:8000/api/v1/github/repositories?q=fastapi&per_page=10&page=1&sort=stars&order=desc",
  );

  await assert.rejects(
    () =>
      client.searchIssues({
        query: "good first issue",
        page: 1,
        perPage: 10,
        sort: "updated",
        order: "desc",
      }),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.status, 429);
      assert.equal(err.isRateLimit, true);
      assert.equal(err.retryAfterSeconds, 30);
      return true;
    },
  );
});

test("API client integrates the backend saved-opportunity list, create, duplicate, and delete contract", async () => {
  const requests: { url: string; method: string; body?: string }[] = [];
  let createCount = 0;
  const savedRecord = {
    id: "3f1c2d9e-7c1b-4d3a-9a51-0e6c2f1b8a77",
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    repository_full_name: "example/repo",
    issue_number: 12,
    description: null,
    language: null,
    labels: ["good first issue"],
    state: "open",
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-01T10:00:00Z",
  };

  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async (input, init) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      requests.push({
        url,
        method,
        body: typeof init?.body === "string" ? init.body : undefined,
      });

      if (method === "GET" && url.includes("/api/v1/opportunities")) {
        return new Response(
          JSON.stringify({
            total_count: 1,
            page: 1,
            per_page: 100,
            items: [savedRecord],
          }),
          { status: 200 },
        );
      }

      if (method === "POST" && url.endsWith("/api/v1/opportunities")) {
        createCount += 1;
        if (createCount === 1) {
          return new Response(JSON.stringify(savedRecord), { status: 201 });
        }
        return new Response(
          JSON.stringify({
            detail: "This GitHub object is already saved.",
            existing_id: savedRecord.id,
          }),
          { status: 409 },
        );
      }

      if (method === "DELETE" && url.endsWith(`/api/v1/opportunities/${savedRecord.id}`)) {
        return new Response(null, { status: 204 });
      }

      return new Response(JSON.stringify({ detail: "Not found" }), { status: 404 });
    },
  });

  const listed = await client.listOpportunities();
  assert.equal(
    requests[0].url,
    "http://localhost:8000/api/v1/opportunities?page=1&per_page=100",
  );
  assert.equal(listed.items.length, 1);
  assert.equal(listed.items[0].id, savedRecord.id);
  assert.equal(listed.items[0].html_url, savedRecord.github_url);
  assert.equal(listed.items[0].saved_at, savedRecord.created_at);

  const created = await client.createOpportunity({
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    labels: ["good first issue"],
    state: "open",
  });
  assert.equal(created.id, savedRecord.id);

  assert.deepEqual(JSON.parse(requests[1].body ?? "{}"), {
    opportunity_type: "issue",
    github_id: 5001,
    github_url: "https://github.com/example/repo/issues/12",
    title: "Improve API error handling",
    labels: ["good first issue"],
    state: "open",
  });

  await assert.rejects(
    () =>
      client.createOpportunity({
        opportunity_type: "issue",
        github_id: 5001,
        github_url: "https://github.com/example/repo/issues/12",
        title: "Improve API error handling",
        labels: ["good first issue"],
        state: "open",
      }),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.status, 409);
      assert.equal(err.isConflict, true);
      assert.equal(err.existingId, savedRecord.id);
      return true;
    },
  );

  await client.deleteOpportunity(savedRecord.id);
  assert.equal(requests[3].method, "DELETE");
  assert.equal(
    requests[3].url,
    `http://localhost:8000/api/v1/opportunities/${savedRecord.id}`,
  );
});

test("API client surfaces missing backend endpoints honestly without fake success", async () => {
  const client = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () => new Response(null, { status: 404 }),
  });

  await assert.rejects(
    () => client.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNotFound, true);
      assert.equal(err.status, 404);
      return true;
    },
  );
});

test("API client translates network failures and 503 service unavailable errors clearly", async () => {
  const networkClient = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () => {
      throw new TypeError("Failed to fetch");
    },
  });

  await assert.rejects(
    () => networkClient.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isNetworkError, true);
      assert.match(err.message, /Network error while contacting the API/);
      return true;
    },
  );

  const dbDownClient = createApiClient({
    baseUrl: "http://localhost:8000",
    fetchImpl: async () =>
      new Response(
        JSON.stringify({ detail: "Database is temporarily unavailable. Please try again." }),
        { status: 503 },
      ),
  });

  await assert.rejects(
    () => dbDownClient.listOpportunities(),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.isServiceUnavailable, true);
      assert.equal(err.status, 503);
      assert.match(err.message, /Discovery search remains available/);
      return true;
    },
  );
});
