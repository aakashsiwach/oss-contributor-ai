"""Evidence-backed opportunity qualification and anti-slop readiness checks."""

from datetime import UTC, datetime
from typing import Any

from app.github_client import GitHubAPIError, GitHubClient
from app.schemas import (
    ISSUE_URL_PATTERN,
    CompetingPullRequest,
    OpportunityType,
    QualificationResponse,
    QualificationSignal,
    ReadinessTier,
    parse_opportunity_url,
)

_STALE_DAYS = 180
_RECENT_DAYS = 30


def _parse_iso_utc(raw_value: Any) -> datetime | None:
    if not isinstance(raw_value, str) or not raw_value.strip():
        return None
    cleaned = raw_value.strip()
    if cleaned.endswith("Z"):
        cleaned = f"{cleaned[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _days_since(dt: datetime | None, now: datetime) -> int | None:
    if dt is None:
        return None
    delta = now - dt.astimezone(UTC)
    return max(0, delta.days)


async def qualify_github_target(
    github_url: str,
    client: GitHubClient,
    *,
    now: datetime | None = None,
) -> QualificationResponse:
    """Assess whether a GitHub repository or issue is healthy, unclaimed, and ready."""
    current_time = now or datetime.now(UTC)
    target_type: OpportunityType = (
        "issue" if ISSUE_URL_PATTERN.match(github_url.strip()) else "repository"
    )
    parsed = parse_opportunity_url(target_type, github_url.strip())
    owner, repo = parsed.repository_full_name.split("/", 1)

    repo_data = await client.get_repository(owner, repo)
    community = await client.get_community_profile(owner, repo)

    signals: list[QualificationSignal] = []
    warnings: list[str] = []
    score = 100

    archived = bool(repo_data.get("archived"))
    disabled = bool(repo_data.get("disabled"))
    if archived or disabled:
        status_label = "archived" if archived else "disabled"
        signals.append(
            QualificationSignal(
                id="repo_active",
                label="Repository active",
                status="fail",
                detail=f"Repository is {status_label} and read-only; do not submit PRs.",
            )
        )
        warnings.append(f"Repository is {status_label}.")
        score -= 70
    else:
        signals.append(
            QualificationSignal(
                id="repo_active",
                label="Repository active",
                status="pass",
                detail="Repository is active and accepting updates.",
            )
        )

    pushed_at = _parse_iso_utc(repo_data.get("pushed_at") or repo_data.get("updated_at"))
    pushed_days = _days_since(pushed_at, current_time)
    if pushed_days is None:
        signals.append(
            QualificationSignal(
                id="recent_activity",
                label="Recent maintenance activity",
                status="warn",
                detail="Last push timestamp unavailable.",
            )
        )
        score -= 10
    elif pushed_days <= _RECENT_DAYS:
        signals.append(
            QualificationSignal(
                id="recent_activity",
                label="Recent maintenance activity",
                status="pass",
                detail=f"Last pushed {pushed_days} days ago.",
            )
        )
    elif pushed_days <= _STALE_DAYS:
        signals.append(
            QualificationSignal(
                id="recent_activity",
                label="Recent maintenance activity",
                status="warn",
                detail=f"Last pushed {pushed_days} days ago; maintainer response may be slower.",
            )
        )
        score -= 15
    else:
        signals.append(
            QualificationSignal(
                id="recent_activity",
                label="Recent maintenance activity",
                status="warn",
                detail=f"No repository push in {pushed_days} days (possible dormant project).",
            )
        )
        warnings.append(f"Repository has had no pushes in {pushed_days} days.")
        score -= 30

    license_obj = repo_data.get("license")
    spdx = (
        license_obj.get("spdx_id")
        if isinstance(license_obj, dict) and isinstance(license_obj.get("spdx_id"), str)
        else None
    )
    if spdx and spdx != "NOASSERTION":
        signals.append(
            QualificationSignal(
                id="license",
                label="Open-source license",
                status="pass",
                detail=f"Detected {spdx} license.",
            )
        )
    else:
        signals.append(
            QualificationSignal(
                id="license",
                label="Open-source license",
                status="warn",
                detail="No standard OSI license metadata detected; verify licensing before contributing.",
            )
        )
        warnings.append("Missing or unrecognized repository license.")
        score -= 10

    files = community.get("files") if isinstance(community, dict) else None
    has_contributing = isinstance(files, dict) and files.get("contributing") is not None
    if has_contributing:
        signals.append(
            QualificationSignal(
                id="contributing_guide",
                label="Contribution guidelines",
                status="pass",
                detail="CONTRIBUTING guide found; review project rules before coding.",
            )
        )
    else:
        signals.append(
            QualificationSignal(
                id="contributing_guide",
                label="Contribution guidelines",
                status="warn",
                detail="No CONTRIBUTING guide detected in community profile.",
            )
        )
        score -= 5

    competing_prs: list[CompetingPullRequest] = []
    if target_type == "issue" and parsed.issue_number is not None:
        issue_data = await client.get_issue(owner, repo, parsed.issue_number)
        issue_state = str(issue_data.get("state") or "").lower()
        is_pr = issue_data.get("pull_request") is not None
        locked = bool(issue_data.get("locked"))
        assignees = issue_data.get("assignees")
        assignee_count = len(assignees) if isinstance(assignees, list) else 0

        if is_pr:
            signals.append(
                QualificationSignal(
                    id="issue_open",
                    label="Open issue status",
                    status="fail",
                    detail="Target URL points to a pull request, not an open issue.",
                )
            )
            warnings.append("Target is already a pull request.")
            score -= 60
        elif issue_state != "open":
            signals.append(
                QualificationSignal(
                    id="issue_open",
                    label="Open issue status",
                    status="fail",
                    detail=f"Issue is {issue_state or 'closed'} and no longer open.",
                )
            )
            warnings.append("Issue is not open.")
            score -= 60
        elif locked:
            signals.append(
                QualificationSignal(
                    id="issue_open",
                    label="Open issue status",
                    status="fail",
                    detail="Issue conversation is locked by maintainers.",
                )
            )
            warnings.append("Issue is locked.")
            score -= 50
        else:
            signals.append(
                QualificationSignal(
                    id="issue_open",
                    label="Open issue status",
                    status="pass",
                    detail="Issue is open and unlocked.",
                )
            )

        if assignee_count > 0:
            signals.append(
                QualificationSignal(
                    id="issue_unclaimed",
                    label="Unclaimed issue",
                    status="warn",
                    detail=f"Issue already has {assignee_count} assignee(s); check comments before starting.",
                )
            )
            warnings.append(f"Issue already has {assignee_count} assignee(s).")
            score -= 25
        else:
            signals.append(
                QualificationSignal(
                    id="issue_unclaimed",
                    label="Unclaimed issue",
                    status="pass",
                    detail="Issue currently has no assignees.",
                )
            )

        try:
            pr_query = f"repo:{parsed.repository_full_name} is:pr is:open {parsed.issue_number}"
            pr_search = await client._get_json(
                "/search/issues",
                {"q": pr_query, "per_page": 5, "page": 1},
            )
            raw_prs = pr_search.get("items") or []
            if isinstance(raw_prs, list):
                for raw_pr in raw_prs[:5]:
                    if not isinstance(raw_pr, dict):
                        continue
                    number = raw_pr.get("number")
                    title = raw_pr.get("title")
                    html_url = raw_pr.get("html_url")
                    if (
                        isinstance(number, int)
                        and isinstance(title, str)
                        and isinstance(html_url, str)
                    ):
                        competing_prs.append(
                            CompetingPullRequest(
                                number=number,
                                title=title[:200],
                                html_url=html_url,
                            )
                        )
            if competing_prs:
                signals.append(
                    QualificationSignal(
                        id="competing_prs",
                        label="Duplicate PR check",
                        status="warn",
                        detail=(
                            f"Found {len(competing_prs)} open PR(s) referencing "
                            f"#{parsed.issue_number}; verify work is not duplicated."
                        ),
                    )
                )
                warnings.append(
                    f"{len(competing_prs)} open PR(s) already reference #{parsed.issue_number}."
                )
                score -= 25
            else:
                signals.append(
                    QualificationSignal(
                        id="competing_prs",
                        label="Duplicate PR check",
                        status="pass",
                        detail=f"No open PRs found referencing #{parsed.issue_number}.",
                    )
                )
        except GitHubAPIError:
            signals.append(
                QualificationSignal(
                    id="competing_prs",
                    label="Duplicate PR check",
                    status="warn",
                    detail="Could not verify competing open PRs due to GitHub search availability.",
                )
            )

    clamped_score = max(0, min(100, score))
    has_fail = any(sig.status == "fail" for sig in signals)
    if has_fail or clamped_score < 40:
        tier: ReadinessTier = "avoid"
    elif clamped_score >= 70 and not competing_prs:
        tier = "ready"
    else:
        tier = "caution"

    return QualificationResponse(
        github_url=parsed.canonical_url,
        target_type=target_type,
        repository_full_name=parsed.repository_full_name,
        issue_number=parsed.issue_number,
        readiness_tier=tier,
        score=clamped_score,
        signals=signals,
        competing_prs=competing_prs,
        warnings=warnings,
        checked_at=current_time,
    )
