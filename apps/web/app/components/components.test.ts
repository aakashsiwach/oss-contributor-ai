import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import GitHubConnectionStatus from "./github-connection-status";
import OpportunityCard from "./opportunity-card";
import SavedOpportunitiesPanel from "./saved-opportunities-panel";
import ToastRegion from "./toast-region";
import DiscoveryDashboard from "../discovery-dashboard";
import type { SavedOpportunity } from "../lib/opportunities";

const SAMPLE_SAVED_ITEMS: SavedOpportunity[] = [
  {
    id: "opp-issue-1",
    opportunity_type: "issue",
    github_id: 5001,
    title: "Improve API error handling",
    repository_full_name: "example/repo",
    html_url: "https://github.com/example/repo/issues/12",
    description: null,
    language: null,
    stargazers_count: null,
    issue_number: 12,
    labels: ["good first issue", "help wanted"],
    comments: 3,
    updated_at: "2026-12-01T09:00:00Z",
    saved_at: "2026-12-01T10:00:00Z",
  },
  {
    id: "opp-repo-2",
    opportunity_type: "repository",
    github_id: 101,
    title: "tiangolo/fastapi",
    repository_full_name: "tiangolo/fastapi",
    html_url: "https://github.com/tiangolo/fastapi",
    description: "FastAPI framework",
    language: "Python",
    stargazers_count: 80000,
    issue_number: null,
    labels: [],
    comments: null,
    updated_at: "2026-12-01T10:00:00Z",
    saved_at: "2026-12-01T11:00:00Z",
  },
];

test("OpportunityCard renders save, checking lock, pending spinner, and inline delete confirmation", () => {
  const unsavedHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "repository",
      title: "tiangolo/fastapi",
      htmlUrl: "https://github.com/tiangolo/fastapi",
      description: "FastAPI framework",
      badgeText: "Python",
      stars: 80000,
      openIssuesCount: 42,
      updatedAt: "2026-12-01T10:00:00Z",
      isSaved: false,
      isPending: false,
      onSave: () => {},
    }),
  );

  assert.match(unsavedHtml, /Repository/);
  assert.match(unsavedHtml, /Save opportunity/);
  assert.match(unsavedHtml, /tiangolo\/fastapi/);

  const checkingHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "repository",
      title: "tiangolo/fastapi",
      htmlUrl: "https://github.com/tiangolo/fastapi",
      isSaved: false,
      isCheckingSaved: true,
      onSave: () => {},
    }),
  );
  assert.match(checkingHtml, /Checking…/);
  assert.match(checkingHtml, /disabled=""/);
  assert.match(checkingHtml, /spinner/);

  const savedPendingHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Improve API error handling",
      htmlUrl: "https://github.com/example/repo/issues/12",
      subtitle: "example/repo",
      badgeText: "#12",
      labels: ["good first issue"],
      isSaved: true,
      isPending: true,
      pendingLabel: "Removing…",
      onSave: () => {},
      onRemove: () => {},
    }),
  );

  assert.match(savedPendingHtml, /Issue/);
  assert.match(savedPendingHtml, /Saved/);
  assert.match(savedPendingHtml, /Removing…/);
  assert.match(savedPendingHtml, /disabled=""/);
  assert.match(savedPendingHtml, /aria-busy="true"/);
  assert.match(savedPendingHtml, /spinner/);

  const confirmingHtml = renderToStaticMarkup(
    React.createElement(OpportunityCard, {
      opportunityType: "issue",
      title: "Improve API error handling",
      htmlUrl: "https://github.com/example/repo/issues/12",
      isSaved: true,
      isConfirmingRemove: true,
      onConfirmRemove: () => {},
      onCancelConfirmRemove: () => {},
    }),
  );
  assert.match(confirmingHtml, /Remove saved item\?/);
  assert.match(confirmingHtml, /Confirm remove/);
  assert.match(confirmingHtml, /Cancel/);
  assert.match(confirmingHtml, /Confirm removing Improve API error handling/);
});

test("SavedOpportunitiesPanel renders loading, refreshing, error, empty CTA, filtered empty, and pagination states", () => {
  const baseProps = {
    items: [] as SavedOpportunity[],
    loading: false,
    error: "",
    filter: "all" as const,
    pendingKeys: new Set<string>(),
    feedback: null,
    onFilterChange: () => {},
    onRefresh: () => {},
    onRemove: () => {},
    onDismissFeedback: () => {},
  };

  const loadingHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, { ...baseProps, loading: true }),
  );
  assert.match(loadingHtml, /Loading saved opportunities…/);
  assert.match(loadingHtml, /aria-busy="true"/);

  const refreshingPopulatedHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      items: SAMPLE_SAVED_ITEMS,
      loading: true,
    }),
  );
  assert.match(refreshingPopulatedHtml, /Syncing saved list…/);
  assert.match(refreshingPopulatedHtml, /Improve API error handling/);

  const errorHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      error: "Saved opportunities endpoint is unavailable on the API (404).",
    }),
  );
  assert.match(errorHtml, /role="alert"/);
  assert.match(errorHtml, /Retry loading/);
  assert.match(errorHtml, /404/);

  const emptyWithCtaHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      onBrowseStarter: () => {},
    }),
  );
  assert.match(emptyWithCtaHtml, /No saved opportunities yet/);
  assert.match(emptyWithCtaHtml, /Browse good first issues/);
  assert.match(emptyWithCtaHtml, /Explore repositories/);

  const filteredEmptyHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      items: [SAMPLE_SAVED_ITEMS[0]],
      filter: "repository",
    }),
  );
  assert.match(filteredEmptyHtml, /No saved repositories/);
  assert.match(filteredEmptyHtml, /Show all saved opportunities/);

  const paginatedHtml = renderToStaticMarkup(
    React.createElement(SavedOpportunitiesPanel, {
      ...baseProps,
      items: SAMPLE_SAVED_ITEMS,
      totalCount: 150,
      onLoadMore: () => {},
    }),
  );
  assert.match(paginatedHtml, /Saved opportunities \(150\)/);
  assert.match(paginatedHtml, /Showing 2 of 150 saved opportunities/);
  assert.match(paginatedHtml, /Load more saved/);
});

test("ToastRegion renders success status and retryable error alerts", () => {
  const html = renderToStaticMarkup(
    React.createElement(ToastRegion, {
      toasts: [
        {
          id: "t-1",
          kind: "success",
          message: 'Saved "tiangolo/fastapi" to your opportunities.',
        },
        {
          id: "t-2",
          kind: "error",
          message: "Network error while contacting the API.",
          actionLabel: "Retry",
          onAction: () => {},
        },
      ],
      onDismiss: () => {},
    }),
  );

  assert.match(html, /role="status"/);
  assert.match(html, /role="alert"/);
  assert.match(html, /Saved &quot;tiangolo\/fastapi&quot; to your opportunities\./);
  assert.match(html, /Network error while contacting the API\./);
  assert.match(html, /Retry/);
  assert.match(html, /Dismiss/);
});

test("DiscoveryDashboard and GitHubConnectionStatus render structured filters, saved panel, and auth readiness", () => {
  const dashboardHtml = renderToStaticMarkup(React.createElement(DiscoveryDashboard));
  assert.match(dashboardHtml, /Language/);
  assert.match(dashboardHtml, /Repository/);
  assert.match(dashboardHtml, /Good first issue/);
  assert.match(dashboardHtml, /Help wanted/);
  assert.match(dashboardHtml, /Unclaimed only/);
  assert.match(dashboardHtml, /Custom label/);
  assert.match(dashboardHtml, /Saved opportunities/);

  const pendingAuthHtml = renderToStaticMarkup(React.createElement(GitHubConnectionStatus));
  assert.match(pendingAuthHtml, /Public discovery/);
  assert.match(pendingAuthHtml, /Connect GitHub \(planned\)/);

  const connectedAuthHtml = renderToStaticMarkup(
    React.createElement(GitHubConnectionStatus, {
      integration: {
        state: {
          status: "connected",
          user: { login: "octocat" },
          note: "Connected",
        },
        onDisconnect: () => {},
      },
    }),
  );
  assert.match(connectedAuthHtml, /Connected as @octocat/);
  assert.match(connectedAuthHtml, /Disconnect/);
});
