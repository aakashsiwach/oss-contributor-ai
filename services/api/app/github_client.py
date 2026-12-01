from typing import Any

import httpx

GITHUB_API = "https://api.github.com"


class GitHubAPIError(Exception):
    """Raised when GitHub returns an unsuccessful response."""


async def search_repositories(query: str, per_page: int = 10) -> dict[str, Any]:
    params = {"q": query, "sort": "updated", "order": "desc", "per_page": per_page}
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(f"{GITHUB_API}/search/repositories", params=params, headers=headers)
    if response.is_error:
        raise GitHubAPIError(f"GitHub repository search failed with status {response.status_code}")
    data = response.json()
    return {
        "total_count": data.get("total_count", 0),
        "items": [
            {
                "id": item["id"],
                "full_name": item["full_name"],
                "description": item.get("description"),
                "html_url": item["html_url"],
                "language": item.get("language"),
                "stargazers_count": item.get("stargazers_count", 0),
                "open_issues_count": item.get("open_issues_count", 0),
                "updated_at": item.get("updated_at"),
            }
            for item in data.get("items", [])
        ],
    }


async def search_issues(query: str, per_page: int = 10) -> dict[str, Any]:
    qualified_query = f"{query} is:issue is:open"
    params = {"q": qualified_query, "sort": "updated", "order": "desc", "per_page": per_page}
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    async with httpx.AsyncClient(timeout=15.0) as client:
        response = await client.get(f"{GITHUB_API}/search/issues", params=params, headers=headers)
    if response.is_error:
        raise GitHubAPIError(f"GitHub issue search failed with status {response.status_code}")
    data = response.json()
    return {
        "total_count": data.get("total_count", 0),
        "items": [
            {
                "id": item["id"],
                "number": item["number"],
                "title": item["title"],
                "html_url": item["html_url"],
                "state": item["state"],
                "repository_url": item["repository_url"],
                "labels": [label["name"] for label in item.get("labels", [])],
                "comments": item.get("comments", 0),
                "updated_at": item.get("updated_at"),
            }
            for item in data.get("items", [])
        ],
    }
