"""Bounded, evidence-backed public issue discovery for the contribution workspace."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.github_client import GitHubAPIError, GitHubClient, GitHubRateLimitError
from app.qualifier import qualify_github_target
from app.schemas import QualificationResponse, parse_opportunity_url
from app.search_filters import LANGUAGE_PATTERN, build_issue_query


class DiscoveryScanRequest(BaseModel):
    """A deliberately bounded scan request; no repository code is executed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(default="good first issue", min_length=2, max_length=120)
    language: str | None = Field(
        default=None, min_length=1, max_length=40, pattern=LANGUAGE_PATTERN
    )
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
    issue, qualification: QualificationResponse | None
) -> tuple[int, str, list[str]]:
    reasons: list[str] = []
    if qualification is None:
        return 0, "review", ["Repository qualification could not be completed."]
    score = qualification.score
    labels = {label.casefold() for label in issue.labels}
    if labels.intersection({"good first issue", "help wanted", "beginner friendly"}):
        score += 8
        reasons.append("Issue carries a contributor-friendly label.")
    if issue.comments <= 5:
        score += 4
        reasons.append("Low discussion volume may make the issue easier to pick up.")
    if qualification.readiness_tier == "avoid":
        return 0, "skip", ["Repository or issue failed a mandatory qualification check."]
    signals = {signal.id: signal for signal in qualification.signals}
    unclaimed = signals.get("issue_unclaimed")
    if unclaimed is None:
        reasons.append("Issue assignment status could not be confirmed.")
        return max(0, min(100, score)), "review", reasons
    if unclaimed.status != "pass":
        reasons.append("Issue has an assignee; avoid competing with an active contributor.")
        return max(0, min(100, score)), "skip", reasons
    license_signal = signals.get("license")
    if license_signal is None or license_signal.status != "pass":
        reasons.append("A recognized repository license could not be confirmed.")
    if qualification.competing_prs:
        score -= 20
        reasons.append("An open pull request may already address this issue.")
    if qualification.readiness_tier == "ready":
        reasons.append("Repository and issue checks passed.")
    else:
        reasons.append("Some repository checks need human attention.")
    score = max(0, min(100, score))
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
        no_assignee=True,
        updated_after=updated_after,
    )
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
                score, recommendation, reasons = _candidate_score(issue, result)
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
