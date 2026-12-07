import http from "node:http";

const VALID_DIFF = `--- a/src/index.ts
+++ b/src/index.ts
@@ -1,2 +1,3 @@
 export function parse(q: string) {
+  if (!q) return "";
   return q.trim();
 }
`;

export async function startMockExternalsServer() {
  let requestedOAuthScope = "read:user";

const recorded = {
    githubRequests: [],
    sandboxRequests: [],
  };

  let createdFork = false;
  let createdBranch = false;

  const server = http.createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) {
      chunks.push(chunk);
    }
    const rawBody = Buffer.concat(chunks).toString("utf8");
    const urlObj = new URL(req.url || "/", "http://127.0.0.1");
    const path = urlObj.pathname;

    res.setHeader("content-type", "application/json");
    if (req.method === "GET" && path === "/__e2e__/recorded") {
      res.end(JSON.stringify(recorded));
      return;
    }

    // Minimal GitHub OAuth flow for the browser E2E suite.
    if (req.method === "GET" && path === "/login/oauth/authorize") {
      const redirectUri = urlObj.searchParams.get("redirect_uri");
      const state = urlObj.searchParams.get("state");
      requestedOAuthScope = urlObj.searchParams.get("scope") || "read:user";
      if (!redirectUri || !state) {
        res.statusCode = 400;
        res.end(JSON.stringify({ error: "missing_oauth_parameters" }));
        return;
      }
      res.statusCode = 302;
      res.setHeader("location", `${redirectUri}?code=e2e-oauth-code&state=${encodeURIComponent(state)}`);
      res.end();
      return;
    }
    if (req.method === "POST" && path === "/login/oauth/access_token") {
      res.end(JSON.stringify({
        access_token: "e2e-user-oauth-token",
        token_type: "bearer",
        scope: requestedOAuthScope,
        expires_in: 28800,
        refresh_token: "e2e-refresh-token",
        refresh_token_expires_in: 15811200,
      }));
      return;
    }
    if (req.method === "GET" && path === "/user") {
      res.end(JSON.stringify({
        id: 9001,
        login: "e2e-user",
        avatar_url: "https://avatars.githubusercontent.com/u/9001",
        name: "E2E User",
      }));
      return;
    }

    if (path.startsWith("/vercel-sandbox/")) {
      recorded.sandboxRequests.push(`${req.method} ${path}`);
      if (req.method === "GET" && path === "/vercel-sandbox/health") {
        res.end(JSON.stringify({ status: "ok", provider: "vercel-sandbox", credentials_configured: true }));
        return;
      }
      if (req.method === "POST" && path === "/vercel-sandbox/sandboxes") {
        res.statusCode = 201;
        res.end(
          JSON.stringify({
            sandboxName: "oss-e2e-sbx-1",
            status: "running",
            telemetry: { vcpus: 1, memoryMb: 2048 },
          }),
        );
        return;
      }
      if (req.method === "POST" && path === "/vercel-sandbox/sandboxes/oss-e2e-sbx-1/files") {
        const manifest = { content: '{"devDependencies":{"vitest":"1.0.0"}}', truncated: false };
        res.end(JSON.stringify({ files: { "package.json": manifest } }));
        return;
      }
      if (req.method === "POST" && path === "/vercel-sandbox/sandboxes/oss-e2e-sbx-1/commands") {
        res.statusCode = 202;
        res.end(JSON.stringify({ sandboxName: "oss-e2e-sbx-1", cmdId: "cmd-e2e-1", status: "running" }));
        return;
      }
      if (req.method === "GET" && path === "/vercel-sandbox/sandboxes/oss-e2e-sbx-1/commands/cmd-e2e-1") {
        res.end(
          JSON.stringify({
            sandboxName: "oss-e2e-sbx-1",
            cmdId: "cmd-e2e-1",
            status: "completed",
            exitCode: 0,
            durationMs: 320,
            stdout: "ALL CHECKS PASSED",
            stderr: "",
            truncated: false,
            telemetry: { vcpus: 1, memoryMb: 2048, activeCpuUsageMs: 280 },
          }),
        );
        return;
      }
      if (req.method === "POST" && path === "/vercel-sandbox/sandboxes/oss-e2e-sbx-1/stop") {
        res.end(
          JSON.stringify({
            sandboxName: "oss-e2e-sbx-1",
            status: "stopped",
            cleanupVerified: true,
            telemetry: { activeCpuUsageMs: 280 },
          }),
        );
        return;
      }
    }

    if (path.startsWith("/api/v1/sandbox/agent-runs")) {
      recorded.sandboxRequests.push(`${req.method} ${path}`);
      if (req.method === "POST") {
        res.end(JSON.stringify({ run_id: "e2e-run-1", status: "completed" }));
        return;
      }
      if (req.method === "GET" && path.endsWith("/result")) {
        res.end(
          JSON.stringify({
            run_id: "e2e-run-1",
            diff_text: VALID_DIFF,
            used_tokens: 450,
            used_seconds: 3,
            used_cost_usd: 0.01,
            events: [
              {
                kind: "command",
                message: "Verified fix in src/index.ts",
                timestamp: "2026-12-02T00:00:00Z",
              },
            ],
          }),
        );
        return;
      }
    }

    if (path === "/v1/query" || path === "/v1/querybatch") {
      res.end(JSON.stringify({ results: [{ vulns: [] }] }));
      return;
    }

    // Mock GitHub API routes
    recorded.githubRequests.push(`${req.method} ${path}`);
    if (path === "/search/repositories") {
      res.end(
        JSON.stringify({
          total_count: 1,
          incomplete_results: false,
          items: [
            {
              id: 101,
              full_name: "example/demo",
              description: "Demo OSS repository for testing <script>window.__xssFired=true</script>",
              html_url: "https://github.com/example/demo",
              language: "TypeScript",
              stargazers_count: 250,
              open_issues_count: 5,
              updated_at: "2026-12-01T12:00:00Z",
            },
          ],
        }),
      );
      return;
    }

    if (path === "/search/issues") {
      const q = urlObj.searchParams.get("q") || "";
      if (q.includes("is:pr")) {
        res.end(JSON.stringify({ total_count: 0, incomplete_results: false, items: [] }));
        return;
      }
      res.end(
        JSON.stringify({
          total_count: 1,
          incomplete_results: false,
          items: [
            {
              id: 501,
              number: 42,
              title: "Handle empty query strings safely",
              html_url: "https://github.com/example/demo/issues/42",
              repository_url: "https://api.github.com/repos/example/demo",
              state: "open",
              comments: 2,
              updated_at: "2026-12-01T12:00:00Z",
              labels: [{ name: "good first issue" }],
            },
          ],
        }),
      );
      return;
    }

    if (path === "/repos/example/demo") {
      res.end(
        JSON.stringify({
          id: 101,
          full_name: "example/demo",
          html_url: "https://github.com/example/demo",
          description: "Demo repository",
          language: "TypeScript",
          default_branch: "main",
          stargazers_count: 250,
          forks_count: 30,
          open_issues_count: 5,
          archived: false,
          disabled: false,
          has_issues: true,
          pushed_at: "2026-12-01T10:00:00Z",
          license: { spdx_id: "MIT", name: "MIT License" },
        }),
      );
      return;
    }

    if (path === "/repos/example/demo/community/profile") {
      res.end(JSON.stringify({ health_percentage: 90, files: { contributing: { url: "CONTRIBUTING.md" } } }));
      return;
    }

    if (path === "/repos/example/demo/issues/42") {
      res.end(
        JSON.stringify({
          id: 501,
          number: 42,
          title: "Handle empty query strings safely",
          state: "open",
          locked: false,
          comments: 1,
          assignees: [],
          labels: [{ name: "good first issue" }],
          pull_request: null,
        }),
      );
      return;
    }

    if (path.startsWith("/repos/example/demo/commits/")) {
      res.end(
        JSON.stringify({
          sha: "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
          commit: { message: "Initial demo commit" },
        }),
      );
      return;
    }

    if (path.startsWith("/repos/example/demo/git/trees/")) {
      res.end(
        JSON.stringify({
          sha: "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
          truncated: false,
          tree: [
            { path: "README.md", type: "blob", size: 120 },
            { path: "package.json", type: "blob", size: 180 },
            { path: "src/index.ts", type: "blob", size: 90 },
          ],
        }),
      );
      return;
    }

    if (path === "/repos/example/demo/contents/README.md") {
      const content = Buffer.from(
        "# Demo Repo\nUntrusted docs <script>window.__xssFired = true;</script>\n",
        "utf8",
      ).toString("base64");
      res.end(JSON.stringify({ type: "file", encoding: "base64", content, sha: "readme-sha" }));
      return;
    }

    if (path === "/repos/example/demo/contents/package.json") {
      const content = Buffer.from(
        JSON.stringify({ name: "demo", scripts: { test: "vitest run", lint: "eslint ." }, dependencies: {} }),
        "utf8",
      ).toString("base64");
      res.end(JSON.stringify({ type: "file", encoding: "base64", content, sha: "pkg-sha" }));
      return;
    }

    if (path === "/repos/example/demo/contents/src/index.ts") {
      const content = Buffer.from("export function parse(q: string) {\n  return q.trim();\n}\n", "utf8").toString(
        "base64",
      );
      res.end(JSON.stringify({ type: "file", encoding: "base64", content, sha: "src-sha" }));
      return;
    }

    if (req.method === "POST" && path === "/repos/example/demo/forks") {
      createdFork = true;
      res.statusCode = 202;
      res.end(
        JSON.stringify({
          full_name: "e2e-user/demo",
          owner: { login: "e2e-user" },
          default_branch: "main",
        }),
      );
      return;
    }

    if (path === "/repos/e2e-user/demo" && createdFork) {
      res.end(JSON.stringify({ full_name: "e2e-user/demo", default_branch: "main" }));
      return;
    }

    if (req.method === "GET" && path === "/repos/e2e-user/demo/contents/src/index.ts") {
      const content = Buffer.from("export function parse(q: string) {\n  return q.trim();\n}\n", "utf8").toString(
        "base64",
      );
      res.end(JSON.stringify({ sha: "fork-file-sha", content, encoding: "base64" }));
      return;
    }

    if (req.method === "POST" && path === "/repos/e2e-user/demo/git/refs") {
      createdBranch = true;
      res.statusCode = 201;
      res.end(JSON.stringify({ ref: "refs/heads/oss-ai/fix", object: { sha: "a1b2c3d4" } }));
      return;
    }

    if (req.method === "PUT" && path.startsWith("/repos/e2e-user/demo/contents/")) {
      res.end(JSON.stringify({ commit: { sha: "commit-new-123" }, content: { sha: "blob-new-123" } }));
      return;
    }

    if (req.method === "GET" && path === "/repos/example/demo/pulls") {
      res.end(JSON.stringify([]));
      return;
    }

    // Real GitHub answers 422 (not 404) when a commit ref does not exist.
    if (req.method === "GET" && /^\/repos\/e2e-user\/demo\/commits\/[^/]+$/.test(path)) {
      res.statusCode = 422;
      res.end(JSON.stringify({ message: "No commit found for SHA" }));
      return;
    }

    if (req.method === "POST" && path === "/repos/example/demo/pulls") {
      res.statusCode = 201;
      res.end(
        JSON.stringify({
          number: 77,
          html_url: "https://github.com/example/demo/pull/77",
          state: "open",
          draft: Boolean(createdBranch),
        }),
      );
      return;
    }

    if (req.method === "GET" && path === "/repos/example/demo/pulls/77") {
      res.end(
        JSON.stringify({
          number: 77,
          html_url: "https://github.com/example/demo/pull/77",
          state: "closed",
          merged: true,
          draft: false,
          head: { sha: "commit-new-123" },
        }),
      );
      return;
    }

    if (path.endsWith("/status")) {
      res.end(JSON.stringify({ state: "success", statuses: [] }));
      return;
    }

    res.statusCode = 404;
    res.end(JSON.stringify({ detail: `Unhandled mock path ${path}`, rawBodyLen: rawBody.length }));
  });

  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  return {
    url: `http://127.0.0.1:${address.port}`,
    recorded,
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}
