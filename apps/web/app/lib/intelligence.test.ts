import assert from "node:assert/strict";
import test from "node:test";
import {
  normalizeQualificationReport,
  normalizeRepoContext,
  normalizeRepoContextList,
} from "./intelligence";

test("normalizeQualificationReport validates readiness tiers, signals, and competing PR URLs", () => {
  const report = normalizeQualificationReport({
    github_url: "https://github.com/tiangolo/fastapi/issues/42",
    target_type: "issue",
    repository_full_name: "tiangolo/fastapi",
    issue_number: 42,
    readiness_tier: "caution",
    score: 75,
    signals: [
      { id: "repo_active", label: "Repository active", status: "pass", detail: "Active" },
      { id: "competing_prs", label: "Duplicate PR check", status: "warn", detail: "1 PR" },
    ],
    competing_prs: [
      { number: 99, title: "Fix #42", html_url: "https://github.com/tiangolo/fastapi/pull/99" },
      { number: 100, title: "Bad PR", html_url: "javascript:alert(1)" },
    ],
    warnings: ["1 open PR references #42"],
    checked_at: "2026-12-02T00:00:00Z",
  });

  assert.equal(report.readiness_tier, "caution");
  assert.equal(report.score, 75);
  assert.equal(report.competing_prs.length, 1);
  assert.equal(report.competing_prs[0].number, 99);

  assert.throws(() =>
    normalizeQualificationReport({
      github_url: "javascript:alert(1)",
      target_type: "issue",
      repository_full_name: "a/b",
      readiness_tier: "ready",
    }),
  );
});

test("normalizeRepoContext and normalizeRepoContextList validate provenance, docs, and OSV findings", () => {
  const listed = normalizeRepoContextList({
    total_count: 1,
    page: 1,
    per_page: 20,
    items: [
      {
        id: "ctx-1",
        opportunity_id: null,
        repository_full_name: "tiangolo/fastapi",
        github_url: "https://github.com/tiangolo/fastapi",
        ref_requested: null,
        commit_sha: "abc123def456",
        status: "ready",
        trust_warning: "Untrusted repository content.",
        osv_status: "checked",
        detected_stack: {
          languages: ["Python"],
          frameworks: ["fastapi"],
          package_managers: ["pip"],
          test_commands: ["pytest"],
          lint_commands: ["ruff check ."],
          ci_workflows: [".github/workflows/ci.yml"],
        },
        repo_map: {
          default_branch: "master",
          total_files: 120,
          truncated: false,
          directories: [{ path: "fastapi", file_count: 45, sample_files: ["fastapi/main.py"] }],
          entrypoints: ["fastapi/main.py"],
          manifests: ["pyproject.toml"],
        },
        project_docs: [
          {
            name: "README",
            path: "README.md",
            sha256: "deadbeef",
            size_bytes: 400,
            truncated: false,
            content: "# FastAPI",
            untrusted: true,
          },
        ],
        dependencies: [
          {
            name: "starlette",
            version: "0.40.0",
            ecosystem: "PyPI",
            manifest_path: "pyproject.toml",
            pinned: true,
          },
        ],
        vulnerabilities: [
          {
            package: "starlette",
            version: "0.40.0",
            ecosystem: "PyPI",
            osv_id: "GHSA-test-0001",
            summary: "Example advisory",
            severity: "MODERATE",
            fixed_versions: ["0.40.1"],
            reference_url: "https://osv.dev/vulnerability/GHSA-test-0001",
            caveat: "Unconfirmed until sandbox verification.",
          },
        ],
        created_at: "2026-12-02T00:00:00Z",
        updated_at: "2026-12-02T00:00:00Z",
      },
    ],
  });

  assert.equal(listed.items.length, 1);
  assert.equal(listed.items[0].commit_sha, "abc123def456");
  assert.equal(listed.items[0].vulnerabilities[0].osv_id, "GHSA-test-0001");
  assert.throws(() => normalizeRepoContext({ id: "ctx-bad", repository_full_name: "a/b" }));
});
