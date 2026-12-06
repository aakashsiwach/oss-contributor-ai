"""Read the in-scope repository files a coding model needs, at the pinned commit.

File contents are untrusted data and are only read, never executed. Protected files and
files with credential-like content are never sent to a model provider.
"""

from app.coding_agent import matches_protected_path
from app.github_client import GitHubClient
from app.patch_rebase import SourceContext
from app.repo_inspector import is_safe_repo_path
from app.validation_engine import contains_secret

MAX_SOURCE_FILES = 15
MAX_SOURCE_FILE_BYTES = 262_144


def _unusable_reason(text: str) -> str | None:
    if "\x00" in text or "�" in text:
        return "not UTF-8 text"
    if "\r" in text:
        return "uses CRLF line endings"
    if contains_secret(text):
        return "contains credential-like content"
    return None


async def collect_source_context(
    client: GitHubClient,
    *,
    repository_full_name: str,
    commit_sha: str,
    allowed_paths: list[str],
    protected_paths: list[str],
    max_chars: int,
) -> SourceContext:
    """Return whole files only: a truncated file cannot be patched reliably."""
    owner, repo = repository_full_name.split("/", 1)
    tree = await client.get_tree(owner, repo, commit_sha)
    blobs = {
        str(entry["path"]): entry
        for entry in tree.get("tree") or []
        if entry.get("type") == "blob" and is_safe_repo_path(str(entry.get("path") or ""))
    }
    # Files named in the plan come before files that are only inside an allowed directory.
    candidates = [path for path in allowed_paths if path in blobs]
    for allowed in allowed_paths:
        prefix = f"{allowed.rstrip('/')}/"
        nested = sorted(path for path in blobs if path.startswith(prefix))
        candidates.extend(nested)
        if allowed not in blobs and not nested and tree.get("truncated"):
            # GitHub cut the listing short, so absence from it proves nothing.
            candidates.append(allowed)

    files: dict[str, str] = {}
    omitted: dict[str, str] = {}
    remaining = max_chars
    for path in dict.fromkeys(candidates):
        entry = blobs.get(path, {})
        size = int(entry.get("size") or 0)
        if matches_protected_path(path, protected_paths):
            omitted[path] = "protected path"
        elif entry.get("mode") == "120000":
            omitted[path] = "symbolic link"
        elif len(files) >= MAX_SOURCE_FILES:
            omitted[path] = "too many files in scope"
        elif size > min(MAX_SOURCE_FILE_BYTES, remaining * 4):
            # A UTF-8 character is at most four bytes, so this file cannot fit.
            omitted[path] = "too large for the context budget"
        else:
            fetched = await client.get_file_content(
                owner, repo, path, ref=commit_sha, max_bytes=MAX_SOURCE_FILE_BYTES
            )
            if fetched is None:
                if path in blobs:
                    omitted[path] = "could not be read"
                continue
            text, actual_size = fetched
            reason = _unusable_reason(text)
            if reason is not None:
                omitted[path] = reason
            elif actual_size > MAX_SOURCE_FILE_BYTES or len(text) > remaining:
                omitted[path] = "too large for the context budget"
            else:
                files[path] = text
                remaining -= len(text)
    return SourceContext(files=files, omitted=omitted, existing=frozenset(blobs))
