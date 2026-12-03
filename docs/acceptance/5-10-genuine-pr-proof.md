# End-to-End Acceptance: 5–10 Genuine Upstream Contribution PRs

This is the final product acceptance proof after implementation and automated verification. The owner performs the live manual verification only after the implementation work is complete.

## Required evidence

The product must create and submit 5–10 genuine, independently reviewable pull requests to upstream repositories through the configured GitHub account and contribution workflow.

Each counted PR must:
- target a real, open, actionable upstream issue or an independently verified maintenance defect;
- be in a repository that permits contributions and has no conflicting existing PR;
- contain a focused, non-empty code or documentation change that addresses the issue;
- be created from a pinned base commit in an isolated workspace;
- pass the repository-appropriate validation policy, with the exact test/check evidence retained;
- include an accurate summary, issue reference, test results, and limitations;
- be created through the platform's single audited GitHub write gateway;
- be traceable to its workflow, task, stage evidence, patch digest, and GitHub PR URL;
- be unique (one PR per contribution task), with retries returning/reconciling the existing PR.

## Safety and quality constraints

- Never create empty, duplicate, speculative, or deliberately low-quality PRs to reach the count.
- Do not submit to repositories that prohibit automated contributions or whose contribution rules are not satisfied.
- Respect rate limits, project contribution guidelines, issue ownership, and existing maintainer work.
- Stop the batch when the quality gate fails; do not lower thresholds to reach 5–10.
- **Never auto-merge any contribution PR.** Maintainers retain merge authority.
- The 5–10 PR count is evidence of real end-to-end capability, not a production quota or recurring target.

## Evidence bundle

For every counted PR retain:
1. upstream repository and issue URL;
2. pinned base commit;
3. qualification rationale and duplicate check;
4. plan and acceptance criteria;
5. changed-file list and patch SHA-256;
6. sandbox/test report and validation outcome;
7. policy authorization record;
8. PR number, URL, creation timestamp, and current review/CI state;
9. correlation IDs linking all eight lifecycle stages.

The acceptance report must list all submitted PRs and clearly distinguish open, closed, and merged states. A merged state can only be recorded from GitHub; the platform must never cause it by merging.
