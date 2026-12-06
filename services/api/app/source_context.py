"""Read the in-scope repository files a coding model needs, at the pinned commit.

File contents are untrusted data and are only read, never executed. Protected files and
files with credential-like content are never sent to a model provider.
"""

from typing import Any

from app.coding_agent import matches_protected_path
from app.github_client import GitHubClient
from app.patch_rebase import SourceContext
from app.repo_inspector import is_safe_repo_path
from app.validation_engine import contains_secret

MAX_SOURCE_FILES = 15
MAX_SOURCE_FETCHES = 30
MAX_OMITTED_LISTED = 20
MAX_SOURCE_FILE_BYTES = 262_144

_BINARY_SUFFIXES = (
    ".7z",
    ".avif",
    ".bin",
    ".bmp",
    ".class",
    ".dll",
    ".dylib",
    ".eot",
    ".exe",
    ".gif",
    ".gz",
    ".ico",
    ".jar",
    ".jpeg",
    ".jpg",
    ".mov",
    ".mp3",
    ".mp4",
    ".ogg",
    ".otf",
    ".pdf",
    ".png",
    ".pyc",
    ".so",
    ".tar",
    ".tgz",
    ".tiff",
    ".ttf",
    ".wasm",
    ".wav",
    ".webm",
    ".webp",
    ".woff",
    ".woff2",
    ".xz",
    ".zip",
)


def _unusable_reason(text: str) -> str | None:
    if "\x00" in text or "�" in text:
        return "not UTF-8 text"
    if "\r" in text:
        return "uses CRLF line endings"
    if contains_secret(text):
        return "contains credential-like content"
    return None


def _blobs(entries: list[dict[str, Any]], kind: str) -> dict[str, dict[str, Any]]:
    return {
        str(entry["path"]): entry
        for entry in entries
        if entry.get("type") == kind and is_safe_repo_path(str(entry.get("path") or ""))
    }


async def collect_source_context(
    client: GitHubClient,
    *,
    repository_full_name: str,
    commit_sha: str,
    allowed_paths: list[str],
    protected_paths: list[str],
    max_chars: int,
) -> SourceContext:
    """Return whole files only: a truncated file cannot be patched reliably.

    Requests, files and listed omissions are all bounded, because an allowed path may be a
    directory holding thousands of files.
    """
    owner, repo = repository_full_name.split("/", 1)
    tree = await client.get_tree(owner, repo, commit_sha)
    truncated = bool(tree.get("truncated"))
    blobs = _blobs(tree.get("tree") or [], "blob")

    # Files named in the plan come before files that are only inside an allowed directory.
    named = [path for path in allowed_paths if path in blobs]
    nested: list[str] = []
    missing: list[str] = []
    fetches = 0
    for allowed in allowed_paths:
        if allowed in blobs:
            continue
        prefix = f"{allowed.rstrip('/')}/"
        inside = sorted(path for path in blobs if path.startswith(prefix))
        if inside:
            nested.extend(inside)
        elif not truncated:
            missing.append(allowed)
        else:
            # GitHub cut the listing short, so absence from it proves nothing.
            fetches += 1
            listing = await client.list_directory_files(owner, repo, allowed, ref=commit_sha)
            if listing is None:
                named.append(allowed)
            else:
                listed = _blobs(listing, "file")
                blobs.update(listed)
                nested.extend(sorted(listed))

    files: dict[str, str] = {}
    omitted: dict[str, str] = {}
    remaining = max_chars

    def omit(path: str, reason: str) -> None:
        nonlocal remaining
        if len(omitted) < MAX_OMITTED_LISTED:
            omitted[path] = reason
            remaining -= len(path) + len(reason)

    for path in dict.fromkeys([*named, *nested]):
        if len(files) >= MAX_SOURCE_FILES or fetches >= MAX_SOURCE_FETCHES:
            break
        entry = blobs.get(path, {})
        size = int(entry.get("size") or 0)
        if matches_protected_path(path, protected_paths):
            omit(path, "protected path")
        elif entry.get("mode") == "120000":
            omit(path, "symbolic link")
        elif path.lower().endswith(_BINARY_SUFFIXES):
            omit(path, "binary file")
        elif size > min(MAX_SOURCE_FILE_BYTES, remaining * 4):
            # A UTF-8 character is at most four bytes, so this file cannot fit.
            omit(path, "too large for the context budget")
        else:
            fetches += 1
            fetched = await client.get_file_content(
                owner, repo, path, ref=commit_sha, max_bytes=MAX_SOURCE_FILE_BYTES
            )
            if fetched is None:
                if path in blobs:
                    omit(path, "could not be read")
                else:
                    missing.append(path)
                continue
            text, actual_size = fetched
            reason = _unusable_reason(text)
            if reason is not None:
                omit(path, reason)
            elif actual_size > MAX_SOURCE_FILE_BYTES or len(text) > remaining:
                omit(path, "too large for the context budget")
            else:
                files[path] = text
                remaining -= len(text)
    return SourceContext(
        files=files,
        omitted=omitted,
        existing=frozenset(blobs),
        missing=missing,
        listing_complete=not truncated,
    )
