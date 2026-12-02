"use client";

import { useState } from "react";
import { formatUpdatedDate, isSafeHttpUrl } from "../lib/discovery";
import type { RepoContextBundle } from "../lib/intelligence";

export type ContextWorkspaceProps = {
  contexts: readonly RepoContextBundle[];
  activeContext: RepoContextBundle | null;
  loadingList: boolean;
  inspecting: boolean;
  deletingId: string | null;
  error: string;
  onSelectContext: (context: RepoContextBundle) => void;
  onInspectUrl: (githubUrl: string, ref?: string) => void;
  onCancelInspect: () => void;
  onDeleteContext: (id: string) => void;
  onRefreshContexts: () => void;
};

type ContextTab = "stack" | "map" | "security";

export default function ContextWorkspace({
  contexts,
  activeContext,
  loadingList,
  inspecting,
  deletingId,
  error,
  onSelectContext,
  onInspectUrl,
  onCancelInspect,
  onDeleteContext,
  onRefreshContexts,
}: ContextWorkspaceProps) {
  const [activeTab, setActiveTab] = useState<ContextTab>("stack");
  const [selectedDocIndex, setSelectedDocIndex] = useState<number>(0);
  const [manualUrl, setManualUrl] = useState<string>("");
  const [manualRef, setManualRef] = useState<string>("");

  const docs = activeContext?.project_docs ?? [];
  const safeDocIndex = selectedDocIndex < docs.length ? selectedDocIndex : 0;
  const activeDoc = docs[safeDocIndex] ?? null;

  return (
    <section id="contexts" className="context-section" aria-labelledby="context-workspace-title">
      <div className="section-heading saved-heading">
        <div>
          <p className="eyebrow">STAGE 2 &amp; 3 · REPOSITORY CONTEXT &amp; OSV INTELLIGENCE</p>
          <h2 id="context-workspace-title">Repository inspection &amp; security findings</h2>
          <p>
            Inspect any repository at a pinned commit SHA without cloning or executing untrusted
            code, and check manifest dependencies against OSV.dev advisories.
          </p>
        </div>
        <button
          type="button"
          className="retry-button"
          onClick={onRefreshContexts}
          disabled={loadingList || inspecting}
          aria-busy={loadingList}
        >
          {loadingList && <span className="spinner" aria-hidden="true" />}
          <span>{loadingList ? "Refreshing…" : "Refresh contexts"}</span>
        </button>
      </div>

      <form
        className="context-inspect-form"
        onSubmit={(event) => {
          event.preventDefault();
          const cleanedUrl = manualUrl.trim();
          if (!cleanedUrl) {
            return;
          }
          onInspectUrl(cleanedUrl, manualRef.trim() || undefined);
        }}
      >
        <div className="control-group context-url-group">
          <label htmlFor="inspect-repo-url">GitHub URL</label>
          <input
            id="inspect-repo-url"
            type="url"
            value={manualUrl}
            disabled={inspecting}
            placeholder="https://github.com/tiangolo/fastapi"
            onChange={(event) => setManualUrl(event.target.value)}
          />
        </div>
        <div className="control-group">
          <label htmlFor="inspect-repo-ref">Branch / SHA</label>
          <input
            id="inspect-repo-ref"
            type="text"
            value={manualRef}
            disabled={inspecting}
            maxLength={120}
            placeholder="default branch"
            onChange={(event) => setManualRef(event.target.value)}
          />
        </div>
        <div className="context-form-actions">
          <button
            type="submit"
            className="save-button"
            disabled={inspecting || !manualUrl.trim()}
            aria-busy={inspecting}
          >
            {inspecting && <span className="spinner" aria-hidden="true" />}
            <span>{inspecting ? "Inspecting…" : "Inspect repository"}</span>
          </button>
          {inspecting && (
            <button
              type="button"
              className="cancel-button"
              onClick={onCancelInspect}
            >
              Cancel
            </button>
          )}
        </div>
      </form>

      {error && (
        <div className="notice error" role="alert">
          <p>{error}</p>
        </div>
      )}

      {contexts.length > 0 && (
        <div className="context-history" role="group" aria-label="Inspected repositories">
          <span className="filter-label">Inspected ({contexts.length}):</span>
          {contexts.map((ctx) => {
            const isSelected = activeContext?.id === ctx.id;
            return (
              <button
                key={ctx.id}
                type="button"
                className={isSelected ? "chip active" : "chip"}
                aria-pressed={isSelected}
                onClick={() => {
                  onSelectContext(ctx);
                  setSelectedDocIndex(0);
                }}
              >
                {ctx.repository_full_name} ({ctx.commit_sha.slice(0, 7)})
              </button>
            );
          })}
        </div>
      )}

      {inspecting && !activeContext && (
        <div className="results-list" aria-busy="true" aria-live="polite">
          <p className="empty-state">Resolving pinned commit SHA, manifests, and OSV advisories…</p>
          <div className="result-card skeleton-card" aria-hidden="true">
            <div className="skeleton-line skeleton-title" />
            <div className="skeleton-line skeleton-body" />
            <div className="skeleton-line skeleton-meta" />
          </div>
        </div>
      )}

      {!inspecting && !activeContext && contexts.length === 0 && !error && (
        <div className="empty-panel" role="status">
          <p className="empty-title">No repository inspected yet</p>
          <p className="empty-state">
            Click <strong>Inspect context</strong> on any discovered or saved opportunity above, or
            paste a GitHub repository URL to inspect its structure, test commands, and dependency
            advisories safely.
          </p>
        </div>
      )}

      {activeContext && (
        <div className="context-card">
          <div className="context-header">
            <div>
              <div className="result-heading">
                <span className="type-badge type-repository">Pinned Context</span>
                {isSafeHttpUrl(activeContext.github_url) ? (
                  <a href={activeContext.github_url} target="_blank" rel="noopener noreferrer">
                    {activeContext.repository_full_name}
                  </a>
                ) : (
                  <span>{activeContext.repository_full_name}</span>
                )}
              </div>
              <p className="context-provenance">
                Commit <code>{activeContext.commit_sha.slice(0, 12)}</code> · Branch{" "}
                <code>{activeContext.ref_requested || activeContext.repo_map.default_branch}</code>{" "}
                · {activeContext.repo_map.total_files.toLocaleString()} files indexed · Inspected{" "}
                {formatUpdatedDate(activeContext.created_at)}
              </p>
            </div>
            <button
              type="button"
              className="remove-button"
              disabled={deletingId === activeContext.id}
              aria-busy={deletingId === activeContext.id}
              onClick={() => onDeleteContext(activeContext.id)}
            >
              {deletingId === activeContext.id ? "Removing…" : "Remove context"}
            </button>
          </div>

          <div className="notice warning" role="note">
            <strong>Untrusted content boundary:</strong> {activeContext.trust_warning}
          </div>

          <div className="tabs context-tabs" role="tablist" aria-label="Context details">
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "stack"}
              className={activeTab === "stack" ? "tab active" : "tab"}
              onClick={() => setActiveTab("stack")}
            >
              Stack &amp; commands
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "map"}
              className={activeTab === "map" ? "tab active" : "tab"}
              onClick={() => setActiveTab("map")}
            >
              Repo map &amp; docs ({docs.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={activeTab === "security"}
              className={activeTab === "security" ? "tab active" : "tab"}
              onClick={() => setActiveTab("security")}
            >
              Dependencies &amp; OSV ({activeContext.vulnerabilities.length})
            </button>
          </div>

          {activeTab === "stack" && (
            <div className="context-pane">
              <div className="stack-grid">
                <div>
                  <h3>Languages</h3>
                  <p className="empty-state">
                    {activeContext.detected_stack.languages.join(", ") || "None detected"}
                  </p>
                </div>
                <div>
                  <h3>Frameworks</h3>
                  <p className="empty-state">
                    {activeContext.detected_stack.frameworks.join(", ") || "None detected"}
                  </p>
                </div>
                <div>
                  <h3>Package managers</h3>
                  <p className="empty-state">
                    {activeContext.detected_stack.package_managers.join(", ") || "None detected"}
                  </p>
                </div>
                <div>
                  <h3>CI workflows</h3>
                  <p className="empty-state">
                    {activeContext.detected_stack.ci_workflows.join(", ") || "None detected"}
                  </p>
                </div>
              </div>

              <div className="commands-box">
                <h3>Detected test &amp; lint commands (untrusted hints — run in sandbox only)</h3>
                {activeContext.detected_stack.test_commands.length === 0 &&
                activeContext.detected_stack.lint_commands.length === 0 ? (
                  <p className="empty-state">No standard test or lint scripts detected.</p>
                ) : (
                  <ul className="command-list">
                    {activeContext.detected_stack.test_commands.map((cmd) => (
                      <li key={`test-${cmd}`}>
                        <span className="cmd-kind">TEST</span> <code>{cmd}</code>
                      </li>
                    ))}
                    {activeContext.detected_stack.lint_commands.map((cmd) => (
                      <li key={`lint-${cmd}`}>
                        <span className="cmd-kind">LINT</span> <code>{cmd}</code>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}

          {activeTab === "map" && (
            <div className="context-pane">
              <div className="stack-grid">
                <div>
                  <h3>Top directories</h3>
                  {activeContext.repo_map.directories.length === 0 ? (
                    <p className="empty-state">No directory entries available.</p>
                  ) : (
                    <ul className="repo-tree-list">
                      {activeContext.repo_map.directories.map((dir) => (
                        <li key={dir.path}>
                          <code>{dir.path}</code> — {dir.file_count} files
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                <div>
                  <h3>Entrypoints &amp; manifests</h3>
                  <p className="empty-state">
                    <strong>Entrypoints:</strong>{" "}
                    {activeContext.repo_map.entrypoints.join(", ") || "None detected"}
                  </p>
                  <p className="empty-state">
                    <strong>Manifests:</strong>{" "}
                    {activeContext.repo_map.manifests.join(", ") || "None detected"}
                  </p>
                </div>
              </div>

              <div className="docs-viewer">
                <h3>Untrusted project documentation</h3>
                {docs.length === 0 ? (
                  <p className="empty-state">No README, CONTRIBUTING, or agent docs fetched.</p>
                ) : (
                  <>
                    <div className="filter-chips" role="tablist" aria-label="Project documents">
                      {docs.map((doc, idx) => (
                        <button
                          key={doc.path}
                          type="button"
                          role="tab"
                          aria-selected={idx === safeDocIndex}
                          className={idx === safeDocIndex ? "chip active" : "chip"}
                          onClick={() => setSelectedDocIndex(idx)}
                        >
                          {doc.name} ({doc.path})
                        </button>
                      ))}
                    </div>
                    {activeDoc && (
                      <div className="doc-preview-box">
                        <p className="doc-meta">
                          Path: <code>{activeDoc.path}</code> · SHA-256:{" "}
                          <code>{activeDoc.sha256.slice(0, 16)}…</code> · {activeDoc.size_bytes}{" "}
                          bytes {activeDoc.truncated ? "(excerpt truncated)" : ""}
                        </p>
                        <pre className="untrusted-pre">{activeDoc.content}</pre>
                      </div>
                    )}
                  </>
                )}
              </div>
            </div>
          )}

          {activeTab === "security" && (
            <div className="context-pane">
              <p className="empty-state">
                Parsed {activeContext.dependencies.length} dependencies · OSV status:{" "}
                <code>{activeContext.osv_status}</code>
              </p>

              {activeContext.vulnerabilities.length === 0 ? (
                <div className="empty-panel" role="status">
                  <p className="empty-title">
                    {activeContext.osv_status === "unavailable"
                      ? "OSV advisory lookup unavailable"
                      : activeContext.osv_status === "skipped_no_pinned"
                        ? "No exact pinned dependency versions to query"
                        : "No OSV advisories matched pinned manifest versions"}
                  </p>
                  <p className="empty-state">
                    Only exact pinned versions (such as <code>==</code> in requirements or exact
                    semver in manifests) are queried against OSV.dev without running package managers.
                  </p>
                </div>
              ) : (
                <div className="results-list">
                  {activeContext.vulnerabilities.map((vuln) => (
                    <article
                      className="result-card vuln-card"
                      key={`${vuln.package}-${vuln.version}-${vuln.osv_id}`}
                    >
                      <div className="result-title">
                        <div className="result-heading">
                          <span className="type-badge type-warn">{vuln.severity}</span>
                          {vuln.reference_url && isSafeHttpUrl(vuln.reference_url) ? (
                            <a href={vuln.reference_url} target="_blank" rel="noopener noreferrer">
                              {vuln.osv_id}: {vuln.package}@{vuln.version}
                            </a>
                          ) : (
                            <span>
                              {vuln.osv_id}: {vuln.package}@{vuln.version}
                            </span>
                          )}
                        </div>
                        <span className="badge">{vuln.ecosystem}</span>
                      </div>
                      <p>{vuln.summary}</p>
                      <p className="vuln-caveat">{vuln.caveat}</p>
                      {vuln.fixed_versions.length > 0 && (
                        <p className="result-meta">
                          <span>Fixed in: {vuln.fixed_versions.join(", ")}</span>
                        </p>
                      )}
                    </article>
                  ))}
                </div>
              )}

              {(activeContext.analysis_findings?.length ?? 0) > 0 && (
                <div className="results-list" style={{ marginTop: "0.75rem" }}>
                  <h4>Stage 3 static & policy leads ({activeContext.analysis_findings?.length})</h4>
                  {activeContext.analysis_findings?.map((finding) => (
                    <article
                      className="result-card vuln-card"
                      key={`${finding.rule_id}-${finding.file_path}-${finding.line_number}`}
                    >
                      <div className="result-title">
                        <div className="result-heading">
                          <span className="type-badge type-warn">
                            {finding.severity} · {finding.confidence} conf
                          </span>
                          <span>
                            <code>{finding.rule_id}</code> — {finding.file_path}:{finding.line_number}
                          </span>
                        </div>
                        <span className="badge">{finding.confirmed ? "confirmed" : "unconfirmed lead"}</span>
                      </div>
                      <p><code>{finding.evidence}</code></p>
                      <p>{finding.remediation}</p>
                      <p className="vuln-caveat">{finding.caveat}</p>
                    </article>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
