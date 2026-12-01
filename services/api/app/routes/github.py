from fastapi import APIRouter, HTTPException, Query

from app.github_client import GitHubAPIError, search_issues, search_repositories

router = APIRouter(prefix="/api/v1/github", tags=["github"])


@router.get("/repositories")
async def repositories(
    q: str = Query(min_length=2, max_length=200, description="GitHub repository search query"),
    per_page: int = Query(default=10, ge=1, le=30),
):
    try:
        return await search_repositories(q, per_page)
    except GitHubAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/issues")
async def issues(
    q: str = Query(min_length=2, max_length=200, description="GitHub issue search query"),
    per_page: int = Query(default=10, ge=1, le=30),
):
    try:
        return await search_issues(q, per_page)
    except GitHubAPIError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
