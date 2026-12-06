"""Bounded, evidence-backed public issue discovery for the contribution workspace."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.github_client import GitHubAPIError, GitHubClient, GitHubRateLimitError
from app.qualifier import qualify_github_target
from app.schemas import QualificationResponse, RepositoryItem, parse_opportunity_url
from app.search_filters import (
    LANGUAGE_PATTERN,
    REPOSITORY_PATTERN,
    build_issue_query,
    build_repository_query,
)


class DiscoveryScanRequest(BaseModel):
    """A deliberately bounded scan request; no repository code is executed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(default="good first issue", min_length=2, max_length=120)
    language: str | None = Field(
        default=None, min_length=1, max_length=40, pattern=LANGUAGE_PATTERN
    )
    repository: str | None = Field(default=None, pattern=REPOSITORY_PATTERN)
    label: Literal["good first issue", "help wanted", "bug"] | None = None
    limit: int = Field(default=8, ge=1, le=10)
    updated_within_days: int = Field(default=180, ge=1, le=365)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        if len(value.strip()) < 2 or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError(
                "Query must contain at least two visible characters and no control characters."
            )
        return value.strip()


class DiscoveryCandidate(BaseModel):
    github_id: int
    number: int
    title: str
    html_url: str
    repository_full_name: str
    labels: list[str]
    comments: int
    updated_at: str | None = None
    qualification: QualificationResponse | None = None
    qualification_error: str | None = None
    score: int = Field(ge=0, le=100)
    recommendation: Literal["contribute", "review", "skip"]
    reasons: list[str]


class DiscoveryScanResponse(BaseModel):
    query: str
    searched_count: int
    qualified_count: int
    candidates: list[DiscoveryCandidate]
    checked_at: datetime


def _issue_target(repository_url: str, issue_number: int) -> tuple[str, str]:
    parsed_url = urlsplit(repository_url)
    if parsed_url.scheme != "https" or parsed_url.netloc != "api.github.com":
        raise ValueError("Unexpected GitHub repository URL.")
    parts = parsed_url.path.strip("/").split("/")
    if len(parts) != 3 or parts[0] != "repos":
        raise ValueError("Unexpected GitHub repository URL.")
    repository_full_name = f"{parts[1]}/{parts[2]}"
    parse_opportunity_url("repository", f"https://github.com/{repository_full_name}")
    issue_url = f"https://github.com/{repository_full_name}/issues/{issue_number}"
    parse_opportunity_url("issue", issue_url)
    return repository_full_name, issue_url


def _candidate_score(
    issue,
    qualification: QualificationResponse | None,
    *,
    preferred_language: str | None = None,
    now: datetime | None = None,
) -> tuple[int, str, list[str]]:
    """Score issues on the product's transparent 30/20/15/15/10/10 rubric.

    Repository qualification remains a hard safety gate and is deliberately not
    overridden by a high relevance score. Search language is treated as an explicit
    skill preference; without one, skill fit receives a neutral half score.
    """

    if qualification is None:
        return 0, "review", ["Repository qualification could not be completed."]
    labels = {label.casefold().replace("-", " ") for label in issue.labels}
    reasons: list[str] = []

    skill_score = 30 if preferred_language else 15
    reasons.append(
        f"Skill match: {skill_score}/30"
        + (
            f" (repository search constrained to {preferred_language})."
            if preferred_language
            else " (no preferred language supplied; neutral score)."
        )
    )

    good_first = bool(labels.intersection({"good first issue", "beginner friendly"}))
    help_wanted = "help wanted" in labels
    contributor_score = (20 if good_first else 0) + (15 if help_wanted else 0)
    reasons.append(f"Contributor-friendly labels: {contributor_score}/35.")

    title = (issue.title or "").strip()
    clarity_score = (
        15 if len(title) >= 24 and len(title.split()) >= 4 else 8 if len(title) >= 12 else 3
    )
    if issue.comments > 50:
        clarity_score = max(0, clarity_score - 5)
    reasons.append(
        f"Issue clarity heuristic: {clarity_score}/15 (title and discussion volume only)."
    )

    signals = {signal.id: signal for signal in qualification.signals}
    activity = signals.get("recent_activity") or signals.get("repository_activity")
    if activity is not None:
        activity_score = (
            10 if activity.status == "pass" else 5 if activity.status == "review" else 0
        )
    else:
        activity_score = 5
    reasons.append(f"Repository activity: {activity_score}/10.")

    freshness_score = 5
    if issue.updated_at:
        try:
            updated = datetime.fromisoformat(str(issue.updated_at))
            age_days = max(0, ((now or datetime.now(updated.tzinfo)) - updated).days)
            freshness_score = (
                10 if age_days <= 14 else 7 if age_days <= 45 else 4 if age_days <= 90 else 1
            )
        except (TypeError, ValueError):
            freshness_score = 5
    reasons.append(f"Issue freshness: {freshness_score}/10.")

    score = max(
        0,
        min(
            100, skill_score + contributor_score + clarity_score + activity_score + freshness_score
        ),
    )
    if qualification.readiness_tier == "avoid":
        return 0, "skip", ["Repository or issue failed a mandatory qualification check.", *reasons]

    unclaimed = signals.get("issue_unclaimed")
    if unclaimed is None:
        reasons.append("Issue assignment status could not be confirmed.")
        return score, "review", reasons
    if unclaimed.status != "pass":
        reasons.append("Issue has an assignee; avoid competing with an active contributor.")
        return score, "skip", reasons

    license_signal = signals.get("license")
    if license_signal is None or license_signal.status != "pass":
        reasons.append("A recognized repository license could not be confirmed.")
    if qualification.competing_prs:
        score = max(0, score - 20)
        reasons.append("An open pull request may already address this issue (-20).")
    recommendation = (
        "contribute"
        if qualification.readiness_tier == "ready"
        and score >= 70
        and license_signal is not None
        and license_signal.status == "pass"
        else "review"
    )
    return score, recommendation, reasons


async def run_discovery_scan(
    client: GitHubClient,
    request: DiscoveryScanRequest,
    *,
    now: datetime | None = None,
) -> DiscoveryScanResponse:
    """Search open, unassigned issues and qualify candidates with bounded concurrency."""
    checked_at = now or datetime.now(UTC)
    updated_after = checked_at.date() - timedelta(days=request.updated_within_days)
    query = build_issue_query(
        request.query,
        language=request.language,
        labels=[request.label] if request.label else None,
        repository=request.repository,
        no_assignee=True,
        updated_after=updated_after,
    )
    query = f"{query} is:issue is:open"
    search = await client.search_issues(
        query, per_page=request.limit, page=1, sort="updated", order="desc"
    )
    semaphore = asyncio.Semaphore(3)

    async def qualify(issue):
        repository_full_name = "Unknown repository"
        async with semaphore:
            try:
                repository_full_name, issue_url = _issue_target(issue.repository_url, issue.number)
                result = await qualify_github_target(issue_url, client, now=checked_at)
                score, recommendation, reasons = _candidate_score(
                    issue, result, preferred_language=request.language, now=checked_at
                )
                return DiscoveryCandidate(
                    github_id=issue.id,
                    number=issue.number,
                    title=issue.title,
                    html_url=issue.html_url,
                    repository_full_name=repository_full_name,
                    labels=issue.labels,
                    comments=issue.comments,
                    updated_at=issue.updated_at,
                    qualification=result,
                    score=score,
                    recommendation=recommendation,
                    reasons=reasons,
                )
            except GitHubRateLimitError:
                raise
            except (GitHubAPIError, ValueError):
                return DiscoveryCandidate(
                    github_id=issue.id,
                    number=issue.number,
                    title=issue.title,
                    html_url=issue.html_url,
                    repository_full_name=repository_full_name,
                    labels=issue.labels,
                    comments=issue.comments,
                    updated_at=issue.updated_at,
                    qualification_error="Could not verify repository and duplicate-PR signals.",
                    score=0,
                    recommendation="review",
                    reasons=["Qualification was incomplete; do not start implementation yet."],
                )

    candidates = await asyncio.gather(*(qualify(issue) for issue in search.items))
    candidates.sort(
        key=lambda candidate: (candidate.score, candidate.updated_at or ""), reverse=True
    )
    return DiscoveryScanResponse(
        query=query,
        searched_count=len(search.items),
        qualified_count=sum(candidate.recommendation == "contribute" for candidate in candidates),
        candidates=candidates,
        checked_at=checked_at,
    )


class PublicRepositoryDiscoveryResponse(BaseModel):
    """Bounded public-repository and issue discovery result for autonomous scans."""

    repository_queries: int
    searched_repositories: int
    searched_issues: int
    repositories: list[RepositoryItem]
    candidates: list[DiscoveryCandidate]
    qualified_count: int
    checked_at: datetime


async def run_public_repository_discovery(
    client: GitHubClient,
    *,
    preferred_languages: list[str],
    preferred_topics: list[str],
    excluded_repositories: list[str],
    now: datetime | None = None,
    repository_limit: int = 5,
    issues_per_repository: int = 3,
) -> PublicRepositoryDiscoveryResponse:
    """Search active public repositories, then qualify a small issue sample in each."""
    checked_at = now or datetime.now(UTC)
    repository_limit = max(1, min(repository_limit, 10))
    issues_per_repository = max(1, min(issues_per_repository, 5))
    excluded = {name.casefold() for name in excluded_repositories}
    languages = list(dict.fromkeys(v.strip() for v in preferred_languages if v.strip()))
    topics = list(dict.fromkeys(v.strip().lower() for v in preferred_topics if v.strip()))
    query_specs: list[tuple[str | None, str | None]] = [
        *((language, None) for language in languages[:3]),
        *((None, topic) for topic in topics[:3]),
    ]
    if not query_specs:
        query_specs = [(None, None)]

    repositories_by_name: dict[str, RepositoryItem] = {}
    repository_queries = 0
    pushed_after = checked_at.date() - timedelta(days=180)
    for language, topic in query_specs[:6]:
        query = build_repository_query(
            "stars:>=10 is:public",
            language=language,
            topic=topic,
            pushed_after=pushed_after,
            exclude_archived=True,
        )
        repository_queries += 1
        try:
            result = await client.search_repositories(
                query, per_page=5, page=1, sort="updated", order="desc"
            )
        except GitHubRateLimitError:
            raise
        except GitHubAPIError:
            continue
        for repository in result.items:
            key = repository.full_name.casefold()
            if key in excluded or repository.open_issues_count <= 0:
                continue
            repositories_by_name.setdefault(key, repository)
            if len(repositories_by_name) >= repository_limit:
                break
        if len(repositories_by_name) >= repository_limit:
            break

    repositories = list(repositories_by_name.values())
    candidates_by_id: dict[int, DiscoveryCandidate] = {}
    searched_issues = 0
    for repository in repositories:
        try:
            scan = await run_discovery_scan(
                client,
                DiscoveryScanRequest(
                    query='(label:"good first issue" OR label:"help wanted" OR label:"bug")',
                    language=repository.language,
                    repository=repository.full_name,
                    limit=issues_per_repository,
                    updated_within_days=180,
                ),
                now=checked_at,
            )
        except GitHubRateLimitError:
            raise
        except GitHubAPIError:
            continue
        searched_issues += scan.searched_count
        for candidate in scan.candidates:
            candidates_by_id.setdefault(candidate.github_id, candidate)

    candidates = list(candidates_by_id.values())
    candidates.sort(
        key=lambda candidate: (candidate.score, candidate.updated_at or ""), reverse=True
    )
    return PublicRepositoryDiscoveryResponse(
        repository_queries=repository_queries,
        searched_repositories=len(repositories),
        searched_issues=searched_issues,
        repositories=repositories,
        candidates=candidates,
        qualified_count=sum(item.recommendation == "contribute" for item in candidates),
        checked_at=checked_at,
    )
