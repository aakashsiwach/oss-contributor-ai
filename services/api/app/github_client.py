import base64
import hashlib
import logging
import re
import threading
import time
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.config import DEFAULT_GITHUB_API_URL, DEFAULT_GITHUB_TIMEOUT_SECONDS, load_settings
from app.schemas import (
    IssueItem,
    IssueSearchResponse,
    IssueSort,
    RepositoryItem,
    RepositorySearchResponse,
    RepositorySort,
    SortOrder,
)

logger = logging.getLogger(__name__)

GITHUB_API = DEFAULT_GITHUB_API_URL
USER_AGENT = "oss-contributor-ai-api/0.1.0"
GITHUB_API_VERSION = "2022-11-28"
MAX_UPSTREAM_MESSAGE_LEN = 200

# Redis is the cross-process cooldown coordinator. During a Redis outage, keep a
# short-lived process-local fallback so a real GitHub 403/429 still cools down
# subsequent jobs handled by this process instead of repeatedly hitting GitHub.
_LOCAL_RATE_LIMIT_LOCK = threading.Lock()
_LOCAL_RATE_LIMIT_UNTIL: dict[str, float] = {}


def _local_rate_limit_remaining(key: str) -> int:
    now = time.monotonic()
    with _LOCAL_RATE_LIMIT_LOCK:
        expired = [name for name, deadline in _LOCAL_RATE_LIMIT_UNTIL.items() if deadline <= now]
        for name in expired:
            _LOCAL_RATE_LIMIT_UNTIL.pop(name, None)
        deadline = _LOCAL_RATE_LIMIT_UNTIL.get(key)
    return max(0, int(deadline - now + 0.999)) if deadline is not None else 0


def _remember_local_rate_limit(key: str, retry_after: int | None) -> None:
    now = time.monotonic()
    deadline = now + max(1, int(retry_after or 60))
    with _LOCAL_RATE_LIMIT_LOCK:
        # Prune expired entries on writes as well as reads to keep this cache bounded
        # by currently rate-limited tokens rather than historical users.
        expired = [name for name, value in _LOCAL_RATE_LIMIT_UNTIL.items() if value <= now]
        for name in expired:
            _LOCAL_RATE_LIMIT_UNTIL.pop(name, None)
        _LOCAL_RATE_LIMIT_UNTIL[key] = max(_LOCAL_RATE_LIMIT_UNTIL.get(key, 0.0), deadline)


class GitHubAPIError(Exception):
    """Base error raised when a GitHub API call fails."""

    def __init__(
        self,
        detail: str,
        *,
        status_code: int = 502,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.retry_after = retry_after


class GitHubRateLimitError(GitHubAPIError):
    """Raised when GitHub rejects requests due to primary or secondary rate limits."""

    def __init__(self, detail: str, *, retry_after: int | None = None) -> None:
        super().__init__(detail, status_code=429, retry_after=retry_after)


class GitHubValidationError(GitHubAPIError):
    """Raised when GitHub rejects a search query as invalid."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail, status_code=422)


class GitHubTimeoutError(GitHubAPIError):
    """Raised when an upstream GitHub request times out."""

    def __init__(self, detail: str = "GitHub API request timed out. Please try again.") -> None:
        super().__init__(detail, status_code=504)


class GitHubUpstreamError(GitHubAPIError):
    """Raised when GitHub is unreachable or returns an unexpected upstream failure."""

    def __init__(self, detail: str) -> None:
        super().__init__(detail, status_code=502)


class GitHubNotFoundError(GitHubAPIError):
    """Raised when the requested GitHub repository, issue, ref, or file does not exist."""

    def __init__(self, detail: str = "GitHub resource not found.") -> None:
        super().__init__(detail, status_code=404)


def build_timeout(timeout_seconds: float = DEFAULT_GITHUB_TIMEOUT_SECONDS) -> httpx.Timeout:
    """Construct granular connect/read/write/pool timeouts for upstream calls."""
    short = min(5.0, timeout_seconds)
    return httpx.Timeout(connect=short, read=timeout_seconds, write=short, pool=short)


def _build_client(timeout_seconds: float = DEFAULT_GITHUB_TIMEOUT_SECONDS) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=build_timeout(timeout_seconds),
        follow_redirects=False,
    )


def _safe_error_json(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _sanitize_upstream_message(raw_message: Any) -> str:
    if not isinstance(raw_message, str):
        return ""
    cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", raw_message).strip()
    if len(cleaned) > MAX_UPSTREAM_MESSAGE_LEN:
        return f"{cleaned[: MAX_UPSTREAM_MESSAGE_LEN - 3].rstrip()}..."
    return cleaned


def _parse_retry_after(response: httpx.Response) -> int | None:
    raw_retry_after = response.headers.get("Retry-After")
    if raw_retry_after:
        try:
            seconds = int(raw_retry_after.strip())
            if seconds > 0:
                return seconds
        except ValueError:
            # RFC 9110 also permits an HTTP-date in Retry-After.
            try:
                retry_at = parsedate_to_datetime(raw_retry_after)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=UTC)
                wait_seconds = retry_at.timestamp() - time.time()
                if wait_seconds > 0:
                    return max(1, int(wait_seconds + 0.999))
            except (TypeError, ValueError, OverflowError):
                pass

    raw_reset = response.headers.get("X-RateLimit-Reset")
    if raw_reset:
        try:
            reset_epoch = int(raw_reset.strip())
            wait_seconds = reset_epoch - int(time.time())
            if wait_seconds > 0:
                return wait_seconds
        except ValueError:
            pass

    return None


def _extract_validation_message(payload: dict[str, Any]) -> str:
    errors = payload.get("errors")
    if isinstance(errors, list) and errors:
        first = errors[0]
        if isinstance(first, dict):
            msg = _sanitize_upstream_message(first.get("message"))
            if msg:
                return msg
    msg = _sanitize_upstream_message(payload.get("message"))
    return msg or "Query rejected by GitHub search API."


def _normalize_labels(raw_labels: Any) -> list[str]:
    if not isinstance(raw_labels, list):
        return []
    labels: list[str] = []
    for label in raw_labels:
        if isinstance(label, dict):
            name = label.get("name")
            if isinstance(name, str) and name:
                labels.append(name)
        elif isinstance(label, str) and label:
            labels.append(label)
    return labels


def _normalize_repository_item(item: Any) -> RepositoryItem:
    if not isinstance(item, dict):
        raise GitHubUpstreamError("GitHub API returned an unexpected repository item format.")
    try:
        return RepositoryItem(
            id=int(item["id"]),
            full_name=str(item["full_name"]),
            description=item.get("description"),
            html_url=str(item["html_url"]),
            language=item.get("language"),
            stargazers_count=int(item.get("stargazers_count") or 0),
            open_issues_count=int(item.get("open_issues_count") or 0),
            updated_at=item.get("updated_at"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise GitHubUpstreamError("GitHub API returned an incomplete repository record.") from exc


def _normalize_issue_item(item: Any) -> IssueItem:
    if not isinstance(item, dict):
        raise GitHubUpstreamError("GitHub API returned an unexpected issue item format.")
    try:
        return IssueItem(
            id=int(item["id"]),
            number=int(item["number"]),
            title=str(item["title"]),
            html_url=str(item["html_url"]),
            state=str(item["state"]),
            repository_url=str(item["repository_url"]),
            labels=_normalize_labels(item.get("labels")),
            comments=int(item.get("comments") or 0),
            updated_at=item.get("updated_at"),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise GitHubUpstreamError("GitHub API returned an incomplete issue record.") from exc


def qualify_issue_query(query: str) -> str:
    """Ensure issue search restricts results to open issues without duplicating qualifiers."""
    tokens = {token.lower() for token in query.split()}
    parts = [query]
    if "is:issue" not in tokens:
        parts.append("is:issue")
    if "is:open" not in tokens:
        parts.append("is:open")
    return " ".join(parts)


class GitHubClient:
    """Authenticated GitHub API client for discovery and authorized contribution writes."""

    def __init__(
        self,
        *,
        http_client: httpx.AsyncClient | None = None,
        api_url: str | None = None,
        token: str | None = None,
        timeout_seconds: float | None = None,
        redis_client: Any | None = None,
    ) -> None:
        settings = load_settings()
        self._http_client = http_client
        self._api_url = (api_url or settings.github_api_url).rstrip("/")
        # Never inherit a server-wide PAT. Callers must pass a per-user OAuth token explicitly.
        self._token = token
        self._redis_client = redis_client
        self._rate_limit_key = (
            "oca:github-cooldown:v1:"
            + hashlib.sha256((token or "anonymous").encode("utf-8")).hexdigest()
        )
        self._timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else settings.github_timeout_seconds
        )

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": USER_AGENT,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        url = f"{self._api_url}{path}"
        headers = self._build_headers()

        local_retry_after = _local_rate_limit_remaining(self._rate_limit_key)
        if local_retry_after:
            raise GitHubRateLimitError(
                "GitHub API requests are paused by a process-local rate-limit cooldown.",
                retry_after=local_retry_after,
            )

        if self._redis_client is not None:
            try:
                cooldown = await self._redis_client.get(self._rate_limit_key)
                if cooldown:
                    ttl = int(await self._redis_client.ttl(self._rate_limit_key))
                    if ttl == -2:
                        # The key expired between GET and TTL; there is no active cooldown.
                        cooldown = None
                    elif ttl == -1:
                        # All cooldown writes use SET EX. A persistent legacy/orphaned
                        # key must not pause this token forever; repair it with a bounded
                        # expiry rather than deleting a potentially active shared signal.
                        repaired = await self._redis_client.expire(self._rate_limit_key, 60)
                        if repaired:
                            raise GitHubRateLimitError(
                                "GitHub API cooldown had no expiry; retrying in 60 seconds.",
                                retry_after=60,
                            )
                        cooldown = None
                    else:
                        raise GitHubRateLimitError(
                            "GitHub API requests are paused by a shared rate-limit cooldown.",
                            retry_after=max(1, ttl),
                        )
            except GitHubRateLimitError:
                raise
            except Exception as exc:  # noqa: BLE001
                # A transient Redis read timeout must not turn every GitHub operation
                # into a failed contribution stage. The client falls back to a local
                # cooldown when GitHub itself reports 403/429 below.
                logger.warning(
                    "Shared GitHub rate-limit coordination unavailable (%s); "
                    "falling back to process-local cooldowns.",
                    type(exc).__name__,
                )
                self._redis_client = None

        try:
            if self._http_client is not None:
                response = await self._http_client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=headers,
                    timeout=build_timeout(self._timeout_seconds),
                )
            else:
                async with _build_client() as client:
                    response = await client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=headers,
                        timeout=build_timeout(self._timeout_seconds),
                    )
        except httpx.TimeoutException as exc:
            logger.warning("GitHub API request timed out on %s", path)
            raise GitHubTimeoutError() from exc
        except httpx.RequestError as exc:
            logger.warning("GitHub API transport failure on %s: %s", path, type(exc).__name__)
            raise GitHubUpstreamError("Unable to reach GitHub API.") from exc

        if response.is_error:
            try:
                self._raise_for_error_response(response, path)
            except GitHubRateLimitError as exc:
                if self._redis_client is not None:
                    try:
                        await self._redis_client.set(
                            self._rate_limit_key, "1", ex=max(1, int(exc.retry_after or 60))
                        )
                    except Exception as redis_exc:  # noqa: BLE001
                        logger.warning(
                            "Failed to publish GitHub cooldown to Redis (%s); "
                            "using a process-local cooldown.",
                            type(redis_exc).__name__,
                        )
                        self._redis_client = None
                        _remember_local_rate_limit(self._rate_limit_key, exc.retry_after)
                else:
                    _remember_local_rate_limit(self._rate_limit_key, exc.retry_after)
                raise
        if response.status_code == 204 or not response.content:
            return {}

        try:
            payload = response.json()
        except ValueError as exc:
            logger.warning("GitHub API returned invalid JSON on %s", path)
            raise GitHubUpstreamError("GitHub API returned invalid JSON.") from exc

        if not isinstance(payload, (dict, list)):
            logger.warning("GitHub API returned unsupported JSON on %s", path)
            raise GitHubUpstreamError("GitHub API returned an unexpected response format.")

        return payload

    async def download_job_logs(self, owner: str, repo: str, job_id: int) -> str:
        """Download a job log without exposing GitHub's short-lived signed URL."""
        path = f"/repos/{owner}/{repo}/actions/jobs/{job_id}/logs"
        headers = self._build_headers()
        client = self._http_client
        if client is None:
            async with _build_client(self._timeout_seconds) as api_client:
                response = await api_client.get(f"{self._api_url}{path}", headers=headers)
        else:
            response = await client.get(f"{self._api_url}{path}", headers=headers)
        if response.status_code not in (301, 302, 303, 307, 308):
            if response.is_error:
                self._raise_for_error_response(response, path)
            raise GitHubUpstreamError("GitHub did not provide a job log download.")
        location = response.headers.get("Location")
        if not location:
            raise GitHubUpstreamError("GitHub returned an invalid job log redirect.")
        # Do not forward the OAuth bearer token to the signed external download host.
        async with httpx.AsyncClient(
            timeout=build_timeout(self._timeout_seconds), follow_redirects=True
        ) as download_client:
            downloaded = await download_client.get(location)
        if downloaded.is_error:
            raise GitHubUpstreamError("Could not download the GitHub job log.")
        return downloaded.text[:500_000]

    async def _get_json(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._request_json("GET", path, params=params)

    def _raise_for_error_response(self, response: httpx.Response, path: str) -> None:
        status = response.status_code
        payload = _safe_error_json(response)
        raw_message = _sanitize_upstream_message(payload.get("message"))
        is_rate_limit = status == 429 or (
            status == 403
            and (
                response.headers.get("X-RateLimit-Remaining") == "0"
                or "rate limit" in raw_message.lower()
            )
        )

        if is_rate_limit:
            retry_after = _parse_retry_after(response)
            logger.warning("GitHub API rate limit encountered on %s (status=%d)", path, status)
            detail = "GitHub API rate limit exceeded. Please retry later."
            if retry_after is not None:
                detail = f"GitHub API rate limit exceeded. Retry after {retry_after} seconds."
            raise GitHubRateLimitError(detail, retry_after=retry_after)

        if status == 401:
            logger.warning("GitHub API returned 401 Unauthorized on %s", path)
            raise GitHubUpstreamError("GitHub API authentication failed on the server.")

        if status == 403:
            logger.warning("GitHub API returned 403 Forbidden on %s", path)
            raise GitHubUpstreamError("GitHub API access was forbidden.")

        if status == 404:
            raise GitHubNotFoundError("Requested GitHub repository, issue, or ref was not found.")

        if status == 422:
            message = _extract_validation_message(payload)
            raise GitHubValidationError(f"Invalid GitHub search query: {message}")

        logger.warning("GitHub API error on %s (status=%d)", path, status)
        raise GitHubUpstreamError(f"GitHub API request failed with status {status}.")

    async def search_repositories(
        self,
        query: str,
        *,
        per_page: int = 10,
        page: int = 1,
        sort: RepositorySort = "updated",
        order: SortOrder = "desc",
    ) -> RepositorySearchResponse:
        params = {
            "q": query,
            "sort": sort,
            "order": order,
            "per_page": per_page,
            "page": page,
        }
        data = await self._get_json("/search/repositories", params)
        raw_items = data.get("items") or []
        if not isinstance(raw_items, list):
            raise GitHubUpstreamError("GitHub API returned an unexpected repository list format.")

        items = [_normalize_repository_item(item) for item in raw_items]
        return RepositorySearchResponse(
            total_count=int(data.get("total_count") or 0),
            page=page,
            per_page=per_page,
            incomplete_results=bool(data.get("incomplete_results", False)),
            items=items,
        )

    async def search_issues(
        self,
        query: str,
        *,
        per_page: int = 10,
        page: int = 1,
        sort: IssueSort = "updated",
        order: SortOrder = "desc",
    ) -> IssueSearchResponse:
        params = {
            "q": qualify_issue_query(query),
            "sort": sort,
            "order": order,
            "per_page": per_page,
            "page": page,
        }
        data = await self._get_json("/search/issues", params)
        raw_items = data.get("items") or []
        if not isinstance(raw_items, list):
            raise GitHubUpstreamError("GitHub API returned an unexpected issue list format.")

        items = [_normalize_issue_item(item) for item in raw_items]
        return IssueSearchResponse(
            total_count=int(data.get("total_count") or 0),
            page=page,
            per_page=per_page,
            incomplete_results=bool(data.get("incomplete_results", False)),
            items=items,
        )

    async def get_repository(self, owner: str, repo: str) -> dict[str, Any]:
        return await self._get_json(f"/repos/{owner}/{repo}", {})

    async def get_authenticated_user(self) -> dict[str, Any]:
        """Return the GitHub identity associated with this user's access token."""
        return await self._get_json("/user", {})

    async def get_community_profile(self, owner: str, repo: str) -> dict[str, Any] | None:
        try:
            return await self._get_json(f"/repos/{owner}/{repo}/community/profile", {})
        except GitHubNotFoundError:
            return None

    async def get_issue(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        return await self._get_json(f"/repos/{owner}/{repo}/issues/{number}", {})

    async def get_commit(self, owner: str, repo: str, ref: str) -> dict[str, Any]:
        encoded_ref = quote(ref, safe="")
        return await self._get_json(f"/repos/{owner}/{repo}/commits/{encoded_ref}", {})

    async def branch_exists(self, owner: str, repo: str, branch_name: str) -> bool:
        """Check an exact branch. The commits API answers 422, not 404, for unknown refs."""
        encoded_branch = quote(branch_name, safe="/")
        try:
            await self._get_json(f"/repos/{owner}/{repo}/git/ref/heads/{encoded_branch}", {})
        except GitHubNotFoundError:
            return False
        return True

    async def get_tree(self, owner: str, repo: str, sha: str) -> dict[str, Any]:
        encoded_sha = quote(sha, safe="")
        return await self._get_json(
            f"/repos/{owner}/{repo}/git/trees/{encoded_sha}",
            {"recursive": "1"},
        )

    async def get_file_content(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        ref: str,
        max_bytes: int = 65_536,
    ) -> tuple[str, int] | None:
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        try:
            payload = await self._get_json(
                f"/repos/{owner}/{repo}/contents/{encoded_path}",
                {"ref": ref},
            )
        except GitHubNotFoundError:
            return None

        # GitHub answers with a list when the path is a directory.
        if not isinstance(payload, dict) or payload.get("type") != "file":
            return None
        size = int(payload.get("size") or 0)
        raw_content = payload.get("content")
        encoding = payload.get("encoding")
        if not isinstance(raw_content, str) or encoding != "base64":
            return None

        try:
            decoded = base64.b64decode(raw_content, validate=False)
        except ValueError:
            return None
        if len(decoded) > max_bytes:
            decoded = decoded[:max_bytes]
        text = decoded.decode("utf-8", errors="replace")
        return text, size

    async def list_directory_files(
        self, owner: str, repo: str, path: str, *, ref: str
    ) -> list[dict[str, Any]] | None:
        """List the files directly inside a directory; ``None`` if it is not a directory."""
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        try:
            payload = await self._request_json(
                "GET", f"/repos/{owner}/{repo}/contents/{encoded_path}", params={"ref": ref}
            )
        except GitHubNotFoundError:
            return None
        if not isinstance(payload, list):
            return None
        return [entry for entry in payload if entry.get("type") == "file"]

    async def get_file_sha(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        ref: str,
    ) -> str | None:
        """Return a file's Git blob SHA without downloading/decoding its contents."""
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        try:
            payload = await self._get_json(
                f"/repos/{owner}/{repo}/contents/{encoded_path}", {"ref": ref}
            )
        except GitHubNotFoundError:
            return None
        if not isinstance(payload, dict) or payload.get("type") != "file":
            return None
        sha = payload.get("sha")
        return sha if isinstance(sha, str) and sha else None

    async def get_file_blob(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        ref: str,
    ) -> tuple[str, str] | None:
        """Fetch raw UTF-8 text and blob SHA for a file at ``ref``."""
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        try:
            payload = await self._get_json(
                f"/repos/{owner}/{repo}/contents/{encoded_path}", {"ref": ref}
            )
        except GitHubNotFoundError:
            return None
        if payload.get("type") != "file" or payload.get("encoding") != "base64":
            return None
        raw = payload.get("content")
        sha = payload.get("sha")
        if not isinstance(raw, str) or not isinstance(sha, str):
            return None
        text = base64.b64decode(raw, validate=False).decode("utf-8", errors="replace")
        return text, sha

    async def create_fork(self, owner: str, repo: str) -> dict[str, Any]:
        return await self._request_json("POST", f"/repos/{owner}/{repo}/forks", json_body={})

    async def create_branch_ref(
        self, owner: str, repo: str, *, branch_name: str, base_sha: str
    ) -> dict[str, Any]:
        return await self._request_json(
            "POST",
            f"/repos/{owner}/{repo}/git/refs",
            json_body={"ref": f"refs/heads/{branch_name}", "sha": base_sha},
        )

    async def put_file_contents(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        branch: str,
        message: str,
        content_text: str,
        sha: str | None = None,
    ) -> dict[str, Any]:
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        body: dict[str, Any] = {
            "message": message,
            "content": base64.b64encode(content_text.encode("utf-8")).decode("ascii"),
            "branch": branch,
        }
        if sha:
            body["sha"] = sha
        return await self._request_json(
            "PUT", f"/repos/{owner}/{repo}/contents/{encoded_path}", json_body=body
        )

    async def put_file_contents_base64(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        branch: str,
        message: str,
        content_base64: str,
        sha: str | None = None,
    ) -> dict[str, Any]:
        """Write already-verified raw bytes without a UTF-8 decode/re-encode round trip."""
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        body: dict[str, Any] = {
            "message": message,
            "content": content_base64,
            "branch": branch,
        }
        if sha:
            body["sha"] = sha
        return await self._request_json(
            "PUT", f"/repos/{owner}/{repo}/contents/{encoded_path}", json_body=body
        )

    async def delete_file_contents(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        branch: str,
        message: str,
        sha: str,
    ) -> dict[str, Any]:
        encoded_path = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        return await self._request_json(
            "DELETE",
            f"/repos/{owner}/{repo}/contents/{encoded_path}",
            json_body={"message": message, "sha": sha, "branch": branch},
        )

    async def create_issue_comment(
        self,
        owner: str,
        repo: str,
        issue_number: int,
        *,
        body: str,
    ) -> dict[str, Any]:
        """Create a comment on a GitHub issue or pull request conversation."""
        return await self._request_json(
            "POST",
            f"/repos/{owner}/{repo}/issues/{issue_number}/comments",
            json_body={"body": body},
        )

    async def create_pull_request(
        self,
        owner: str,
        repo: str,
        *,
        title: str,
        head: str,
        base: str,
        body: str,
        draft: bool = True,
    ) -> dict[str, Any]:
        return await self._request_json(
            "POST",
            f"/repos/{owner}/{repo}/pulls",
            json_body={
                "title": title,
                "head": head,
                "base": base,
                "body": body,
                "draft": draft,
            },
        )

    async def get_pull_request(self, owner: str, repo: str, number: int) -> dict[str, Any]:
        return await self._get_json(f"/repos/{owner}/{repo}/pulls/{number}", {})

    async def find_pull_request_by_head(
        self,
        owner: str,
        repo: str,
        head: str,
    ) -> dict[str, Any] | None:
        """Find an upstream PR for an exact fork-owner:branch head.

        Uses the pulls list rather than search: the search index lags new PRs, and its
        ``head:`` qualifier cannot express the fork owner.
        """
        head_owner, _, head_branch = head.partition(":")
        items = await self._request_json(
            "GET",
            f"/repos/{owner}/{repo}/pulls",
            params={"state": "all", "head": head, "per_page": 100},
        )
        if not isinstance(items, list):
            raise GitHubUpstreamError("GitHub API returned an unexpected pull request list format.")
        for item in items:
            if not isinstance(item, dict):
                continue
            # GitHub ignores a malformed head filter, so never trust the first result.
            remote_head = item.get("head") or {}
            remote_owner = str((remote_head.get("user") or {}).get("login") or "")
            if (
                remote_head.get("ref") != head_branch
                or remote_owner.casefold() != head_owner.casefold()
            ):
                continue
            number = item.get("number")
            if isinstance(number, int):
                return await self.get_pull_request(owner, repo, number)
        return None

    async def get_combined_commit_status(self, owner: str, repo: str, ref: str) -> dict[str, Any]:
        encoded_ref = quote(ref, safe="")
        return await self._get_json(f"/repos/{owner}/{repo}/commits/{encoded_ref}/status", {})


async def search_repositories(
    query: str,
    per_page: int = 10,
    *,
    page: int = 1,
    sort: RepositorySort = "updated",
    order: SortOrder = "desc",
) -> dict[str, Any]:
    """Convenience wrapper preserving module-level search_repositories calls."""
    client = GitHubClient()
    result = await client.search_repositories(
        query,
        per_page=per_page,
        page=page,
        sort=sort,
        order=order,
    )
    return result.model_dump()


async def search_issues(
    query: str,
    per_page: int = 10,
    *,
    page: int = 1,
    sort: IssueSort = "updated",
    order: SortOrder = "desc",
) -> dict[str, Any]:
    """Convenience wrapper preserving module-level search_issues calls."""
    client = GitHubClient()
    result = await client.search_issues(
        query,
        per_page=per_page,
        page=page,
        sort=sort,
        order=order,
    )
    return result.model_dump()
