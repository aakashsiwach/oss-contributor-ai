from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AfterValidator

from app.auth import SESSION_COOKIE, get_settings, resolve_session_user
from app.discovery_engine import DiscoveryScanRequest, DiscoveryScanResponse, run_discovery_scan
from app.github_client import GitHubAPIError, GitHubClient
from app.models import GitHubCredential
from app.qualifier import qualify_github_target
from app.schemas import (
    ErrorResponse,
    IssueSearchResponse,
    IssueSort,
    QualificationResponse,
    RepositorySearchResponse,
    RepositorySort,
    SortOrder,
)
from app.search_filters import (
    LANGUAGE_PATTERN,
    MAX_LABELS,
    REPOSITORY_PATTERN,
    TOPIC_PATTERN,
    build_issue_query,
    build_repository_query,
    validate_labels,
)
from app.user_github_client import get_user_github_client

router = APIRouter(prefix="/api/v1/github", tags=["github"])

MAX_SEARCH_RESULTS = 1000


def _validate_search_query(value: str) -> str:
    cleaned = value.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("Search query must not contain control characters.")
    if len(cleaned) < 2:
        raise ValueError("Search query must contain at least 2 non-whitespace characters.")
    if len(cleaned) > 200:
        raise ValueError("Search query must be at most 200 characters.")
    return cleaned


SearchQuery = Annotated[
    str,
    Query(
        min_length=2,
        max_length=200,
        description="GitHub search query (2 to 200 non-whitespace characters).",
    ),
    AfterValidator(_validate_search_query),
]


def get_github_client(request: Request) -> GitHubClient:
    """Use the caller's OAuth token when signed in, otherwise anonymous public access."""
    settings = get_settings(request)
    session_token = getattr(request, "cookies", {}).get(SESSION_COOKIE)
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_token and session_factory is not None:
        with session_factory() as session:
            user = resolve_session_user(session, session_token)
            if user is not None:
                should_be_admin = user.github_user_id in settings.auth.admin_github_user_ids
                if user.is_admin != should_be_admin:
                    user.is_admin = should_be_admin
                    session.commit()
                # A session without a saved GitHub credential may still use public
                # discovery, but must never inherit a server-wide token.
                if settings.auth.configured and session.get(GitHubCredential, user.id) is not None:
                    return get_user_github_client(request, session, user.id)
    return GitHubClient(
        http_client=getattr(request.app.state, "http_client", None),
        api_url=settings.github_api_url,
        token="",
        timeout_seconds=settings.github_timeout_seconds,
    )


def _validate_pagination_window(page: int, per_page: int) -> None:
    if (page - 1) * per_page >= MAX_SEARCH_RESULTS:
        raise HTTPException(
            status_code=422,
            detail="Pagination offset exceeds GitHub's 1,000-result search limit.",
        )


def _to_http_exception(exc: GitHubAPIError) -> HTTPException:
    headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
    return HTTPException(status_code=exc.status_code, detail=exc.detail, headers=headers)


PerPageParam = Annotated[
    int,
    Query(ge=1, le=30, description="Results per page (1-30)."),
]
PageParam = Annotated[
    int,
    Query(ge=1, le=100, description="Page number (1-100)."),
]
LanguageFilter = Annotated[
    str | None,
    Query(
        pattern=LANGUAGE_PATTERN,
        description="Adds `language:` (e.g. `python`, `C++`, `Jupyter Notebook`).",
    ),
]
LabelFilter = Annotated[
    list[str] | None,
    Query(
        alias="label",
        description=(
            f"Adds `label:` per value (repeatable, up to {MAX_LABELS}). "
            "Multiple labels must all match."
        ),
    ),
    AfterValidator(validate_labels),
]


@router.get(
    "/repositories",
    response_model=RepositorySearchResponse,
    responses={
        422: {"model": ErrorResponse, "description": "Invalid query or pagination parameters"},
        429: {"model": ErrorResponse, "description": "GitHub API rate limit exceeded"},
        502: {"model": ErrorResponse, "description": "GitHub API upstream failure"},
        504: {"model": ErrorResponse, "description": "GitHub API timeout"},
    },
)
async def repositories(
    q: SearchQuery,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    per_page: PerPageParam = 10,
    page: PageParam = 1,
    sort: Annotated[RepositorySort, Query(description="Repository sort field.")] = "updated",
    order: Annotated[SortOrder, Query(description="Sort direction.")] = "desc",
    language: LanguageFilter = None,
    topic: Annotated[
        str | None,
        Query(
            pattern=TOPIC_PATTERN, description="Adds `topic:` (lowercase, e.g. `machine-learning`)."
        ),
    ] = None,
    min_stars: Annotated[
        int | None,
        Query(ge=0, le=10_000_000, description="Adds `stars:>=N`."),
    ] = None,
    pushed_after: Annotated[
        date | None,
        Query(description="Adds `pushed:>=YYYY-MM-DD` to find recently active repositories."),
    ] = None,
    exclude_archived: Annotated[
        bool,
        Query(description="Adds `archived:false` when true."),
    ] = False,
) -> RepositorySearchResponse:
    _validate_pagination_window(page, per_page)
    query = build_repository_query(
        q,
        language=language,
        topic=topic,
        min_stars=min_stars,
        pushed_after=pushed_after,
        exclude_archived=exclude_archived,
    )
    try:
        return await client.search_repositories(
            query,
            per_page=per_page,
            page=page,
            sort=sort,
            order=order,
        )
    except GitHubAPIError as exc:
        raise _to_http_exception(exc) from exc


@router.get(
    "/issues",
    response_model=IssueSearchResponse,
    responses={
        422: {"model": ErrorResponse, "description": "Invalid query or pagination parameters"},
        429: {"model": ErrorResponse, "description": "GitHub API rate limit exceeded"},
        502: {"model": ErrorResponse, "description": "GitHub API upstream failure"},
        504: {"model": ErrorResponse, "description": "GitHub API timeout"},
    },
)
async def issues(
    q: SearchQuery,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    per_page: PerPageParam = 10,
    page: PageParam = 1,
    sort: Annotated[IssueSort, Query(description="Issue sort field.")] = "updated",
    order: Annotated[SortOrder, Query(description="Sort direction.")] = "desc",
    language: LanguageFilter = None,
    labels: LabelFilter = None,
    repo: Annotated[
        str | None,
        Query(pattern=REPOSITORY_PATTERN, description="Adds `repo:owner/name`."),
    ] = None,
    no_assignee: Annotated[
        bool,
        Query(description="Adds `no:assignee` to find unclaimed issues when true."),
    ] = False,
    updated_after: Annotated[
        date | None,
        Query(description="Adds `updated:>=YYYY-MM-DD`."),
    ] = None,
) -> IssueSearchResponse:
    _validate_pagination_window(page, per_page)
    query = build_issue_query(
        q,
        language=language,
        labels=labels,
        repository=repo,
        no_assignee=no_assignee,
        updated_after=updated_after,
    )
    try:
        return await client.search_issues(
            query,
            per_page=per_page,
            page=page,
            sort=sort,
            order=order,
        )
    except GitHubAPIError as exc:
        raise _to_http_exception(exc) from exc


@router.get(
    "/qualify",
    response_model=QualificationResponse,
    responses={
        404: {"model": ErrorResponse, "description": "GitHub repository or issue not found"},
        422: {"model": ErrorResponse, "description": "Invalid GitHub repository or issue URL"},
        429: {"model": ErrorResponse, "description": "GitHub API rate limit exceeded"},
        502: {"model": ErrorResponse, "description": "GitHub API upstream failure"},
        504: {"model": ErrorResponse, "description": "GitHub API timeout"},
    },
)
async def qualify(
    github_url: Annotated[
        str,
        Query(
            min_length=19,
            max_length=500,
            description="Canonical GitHub repository or issue URL.",
        ),
    ],
    client: Annotated[GitHubClient, Depends(get_github_client)],
) -> QualificationResponse:
    try:
        return await qualify_github_target(github_url, client)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GitHubAPIError as exc:
        raise _to_http_exception(exc) from exc


@router.post(
    "/discover",
    response_model=DiscoveryScanResponse,
    responses={
        422: {"model": ErrorResponse, "description": "Invalid discovery request"},
        429: {"model": ErrorResponse, "description": "GitHub API rate limit exceeded"},
        502: {"model": ErrorResponse, "description": "GitHub API upstream failure"},
        504: {"model": ErrorResponse, "description": "GitHub API timeout"},
    },
)
async def discover_opportunities(
    payload: DiscoveryScanRequest,
    client: Annotated[GitHubClient, Depends(get_github_client)],
) -> DiscoveryScanResponse:
    """Find and rank a bounded batch of open, unassigned public contribution issues."""
    try:
        return await run_discovery_scan(client, payload)
    except GitHubAPIError as exc:
        raise _to_http_exception(exc) from exc
