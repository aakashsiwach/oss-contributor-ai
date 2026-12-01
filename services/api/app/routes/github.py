from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AfterValidator

from app.github_client import GitHubAPIError, GitHubClient
from app.schemas import (
    ErrorResponse,
    IssueSearchResponse,
    IssueSort,
    RepositorySearchResponse,
    RepositorySort,
    SortOrder,
)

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
    http_client = getattr(request.app.state, "http_client", None)
    return GitHubClient(http_client=http_client)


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
) -> RepositorySearchResponse:
    _validate_pagination_window(page, per_page)
    try:
        return await client.search_repositories(
            q,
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
) -> IssueSearchResponse:
    _validate_pagination_window(page, per_page)
    try:
        return await client.search_issues(
            q,
            per_page=per_page,
            page=page,
            sort=sort,
            order=order,
        )
    except GitHubAPIError as exc:
        raise _to_http_exception(exc) from exc
