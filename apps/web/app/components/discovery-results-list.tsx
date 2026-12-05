"use client";

import OpportunityCard from "./opportunity-card";
import type { QualificationReport } from "../lib/intelligence";
import { extractRepoFullName, type Issue, type Repository, type SearchMode } from "../lib/discovery";
import {
  type CreateOpportunityRequest,
  findSavedOpportunityMatch,
  getOpportunityKey,
  issueToOpportunityRequest,
  repositoryToOpportunityRequest,
  type SavedOpportunity,
} from "../lib/opportunities";

export type DiscoveryResultsListProps = {
  mode: SearchMode;
  repositories: Repository[];
  issues: Issue[];
  savedItems: SavedOpportunity[];
  pendingKeys: ReadonlySet<string>;
  isCheckingSaved: boolean;
  confirmingKey: string | null;
  qualifyingKeys: ReadonlySet<string>;
  qualifications: ReadonlyMap<string, QualificationReport>;
  qualificationErrors: ReadonlyMap<string, string>;
  inspectingKey: string | null;
  onSave: (payload: CreateOpportunityRequest) => void;
  onRemove: (item: SavedOpportunity) => void;
  onSetConfirmingKey: (key: string | null) => void;
  onQualify: (key: string, githubUrl: string) => void;
  onInspect: (key: string, githubUrl: string, savedOpportunityId?: string) => void;
};

/** GitHub search results for the Discover tab (repositories or open issues). */
export default function DiscoveryResultsList(props: DiscoveryResultsListProps) {
  const { mode, repositories, issues, savedItems } = props;

  // Save/remove/qualify/inspect wiring shared by repository and issue cards.
  function cardState(
    type: "repository" | "issue",
    id: number,
    htmlUrl: string,
    request: () => CreateOpportunityRequest,
  ) {
    const key = getOpportunityKey(type, id);
    const savedMatch = findSavedOpportunityMatch(savedItems, type, id);
    return {
      isSaved: Boolean(savedMatch),
      isPending: props.pendingKeys.has(key),
      isCheckingSaved: props.isCheckingSaved,
      pendingLabel: savedMatch ? "Removing…" : "Saving…",
      isConfirmingRemove: props.confirmingKey === key,
      isQualifying: props.qualifyingKeys.has(key),
      qualification: props.qualifications.get(key) ?? null,
      qualificationError: props.qualificationErrors.get(key) ?? null,
      isInspecting: props.inspectingKey === key,
      onSave: () => props.onSave(request()),
      onRemove: savedMatch ? () => props.onRemove(savedMatch) : undefined,
      onRequestConfirmRemove: savedMatch ? () => props.onSetConfirmingKey(key) : undefined,
      onCancelConfirmRemove: () => props.onSetConfirmingKey(null),
      onConfirmRemove: savedMatch ? () => props.onRemove(savedMatch) : undefined,
      onQualify: () => props.onQualify(key, htmlUrl),
      onInspect: () => props.onInspect(key, htmlUrl, savedMatch?.id),
    };
  }

  return (
    <div className="results-list">
      {mode === "repositories" &&
        repositories.map((repo) => (
          <OpportunityCard
            key={repo.id}
            opportunityType="repository"
            title={repo.full_name}
            htmlUrl={repo.html_url}
            description={repo.description}
            badgeText={repo.language || "Language not specified"}
            stars={repo.stargazers_count}
            openIssuesCount={repo.open_issues_count}
            updatedAt={repo.updated_at}
            {...cardState("repository", repo.id, repo.html_url, () => repositoryToOpportunityRequest(repo))}
          />
        ))}

      {mode === "issues" &&
        issues.map((issue) => (
          <OpportunityCard
            key={issue.id}
            opportunityType="issue"
            title={issue.title}
            htmlUrl={issue.html_url}
            subtitle={extractRepoFullName(issue.repository_url)}
            badgeText={`#${issue.number}`}
            labels={issue.labels}
            comments={issue.comments}
            updatedAt={issue.updated_at}
            {...cardState("issue", issue.id, issue.html_url, () => issueToOpportunityRequest(issue))}
          />
        ))}
    </div>
  );
}
