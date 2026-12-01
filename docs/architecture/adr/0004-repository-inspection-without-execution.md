# ADR-0004: Repository inspection via GitHub archives, never executing code

- **Status:** Proposed
- **Date:** 2026-12-02

## Context
Stage 2 needs a repository's structure, manifests, docs and selected files at a pinned commit. `git clone` of untrusted repositories has a history of attack surface (hooks, submodules, filters, LFS), and any build or package step executes attacker code (threat T10).

## Decision
- Resolve the default branch, or an explicit ref, to a **commit SHA** via the GitHub REST API. All later reads use that SHA.
- Read the tree with `GET /repos/{o}/{r}/git/trees/{sha}?recursive=1` and fetch individual files through the contents/blobs API, **or** download the tarball for that SHA and extract it in-process with strict limits. Limits:
  - total bytes, file count, per-file size and path depth;
  - reject absolute paths, `..`, symlinks and hardlinks;
  - never write outside a per-task temporary directory.
- **No subprocesses** in the inspection path: no git, no package managers, no build tools. Detection (language, framework, package manager, test command) is done by **parsing** manifests (`pyproject.toml`, `package.json`, `go.mod`, `Cargo.toml`, `pom.xml`, …) with size-capped parsers.
- README, CONTRIBUTING, agent-instruction files and issue text are stored as **untrusted content**: length-capped, tagged with their source path and SHA, and never interpreted as instructions.
- Each context bundle records provenance: repository, commit SHA, file paths and digests, and fetch time.

## Alternatives
- Shallow `git clone` inside a sandbox: needed later for patch application, but heavier and unnecessary for inspection.
- The GraphQL API: fewer calls, but more complex for tree walks.

## Consequences
Inspection is safe to run on the API or worker host. Large repositories are truncated by design, and the bundle records what was omitted. A test enforces that the inspection modules make no subprocess calls.
