"""Single audited GitHub write gateway for Stage 7 draft pull requests.

Threat Model (§5.2 & T14) invariants:
- Task-bound contribution writes require an explicit server-side
  ``TaskApproval(decision='approved')`` bound to the exact ``patch_sha256``
  verified immediately before every write call.
- Standalone repository forks require an explicit MCP ``github:write`` invocation
  and the authenticated user's ``public_repo`` (or broader ``repo``) scope.
- GitHub write operations are centralized here and user-initiated fork actions are
  recorded in the metadata-only user audit log.
- Zero subprocess execution: unified diffs are parsed and applied in-memory.
- Never auto-merges and always creates pull requests with ``draft=True``.
"""

import hashlib
import hmac
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import owned_by
from app.coding_agent import (
    ScopeViolationError,
    parse_and_validate_patch,
    validate_patch_artifacts,
    verify_patch_digest,
)
from app.config import Settings
from app.crypto import DecryptionError, TokenCipher
from app.github_client import GitHubAPIError, GitHubClient, GitHubNotFoundError
from app.github_permissions import has_public_repository_write_scope
from app.models import (
    ContributionPatchArtifact,
    ContributionPullRequest,
    ContributionSubmissionAttempt,
    ContributionTask,
    GitHubCredential,
    User,
    UserAuditEvent,
)
from app.patch_rebase import split_lines
from app.review_service import get_latest_approval
from app.schemas import CreatePullRequestRequest, PullRequestResponse
from app.task_lifecycle import actor_label, record_audit_event, transition_task_state

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_BRANCH_SAFE_RE = re.compile(r"[^A-Za-z0-9._/-]+")


class ApprovalRequiredError(Exception):
    """Raised when a GitHub write lacks a matching patch-hash-bound approval."""


class DuplicatePullRequestError(Exception):
    """Raised when a draft PR already exists for the task."""

    def __init__(self, existing: ContributionPullRequest) -> None:
        super().__init__(f"Draft PR #{existing.pr_number} already exists for this task.")
        self.existing = existing


class GitHubWriteAuthError(Exception):
    """Raised when no user GitHub write credential is available."""


def get_pull_request_for_task(
    session: Session,
    task_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> ContributionPullRequest | None:
    return session.scalars(
        select(ContributionPullRequest).where(
            ContributionPullRequest.task_id == task_id,
            owned_by(ContributionPullRequest, owner_id),
        )
    ).one_or_none()


async def create_repository_fork(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    repository_full_name: str,
    client: GitHubClient,
) -> dict[str, Any]:
    """Create or return the authenticated user's fork of a public repository.

    This is an explicit user-initiated GitHub write. It is idempotent for an
    existing fork of the same upstream repository and records metadata-only
    success/failure events in the user audit log.
    """
    if owner_id is None or not has_public_repository_write_scope(session, owner_id):
        raise GitHubWriteAuthError(
            "Reconnect GitHub and grant public_repo permission before creating repository forks."
        )

    if not isinstance(repository_full_name, str) or len(repository_full_name) > 150:
        raise ValueError("repository_full_name must be in owner/repository format.")
    parts = repository_full_name.strip().split("/")
    if len(parts) != 2 or any(
        not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part) or part in {".", ".."} for part in parts
    ):
        raise ValueError("repository_full_name must be a valid owner/repository name.")

    upstream_owner, repo_name = parts
    canonical_upstream = f"{upstream_owner}/{repo_name}"
    user = session.get(User, owner_id)
    if user is None:
        raise GitHubWriteAuthError(
            "Reconnect GitHub to confirm the account that will own the fork."
        )

    def record_audit(outcome: str, details: dict[str, Any]) -> None:
        session.add(
            UserAuditEvent(
                user_id=owner_id,
                action="repository_fork",
                outcome=outcome,
                target=canonical_upstream,
                details=details,
            )
        )
        session.commit()

    try:
        github_account = await client.get_authenticated_user()
        github_login = str(github_account.get("login") or "")
        try:
            github_user_id = int(github_account.get("id") or 0)
        except (TypeError, ValueError):
            github_user_id = 0
        if not github_login or github_user_id != user.github_user_id:
            raise GitHubWriteAuthError(
                "The connected GitHub credential does not match the signed-in workspace account."
            )

        upstream = await client.get_repository(upstream_owner, repo_name)
        if upstream.get("private"):
            raise ValueError(
                "Only public repositories can be forked through this contribution workflow."
            )
        if upstream.get("disabled"):
            raise ValueError("Disabled repositories cannot be forked.")

        try:
            existing = await client.get_repository(github_login, repo_name)
        except GitHubNotFoundError:
            existing = None

        if existing is not None:
            parent = existing.get("parent")
            parent_name = parent.get("full_name") if isinstance(parent, dict) else None
            if (
                existing.get("fork")
                and str(parent_name or "").casefold() == canonical_upstream.casefold()
            ):
                fork_full_name = str(existing.get("full_name") or f"{github_login}/{repo_name}")
                fork_url = str(existing.get("html_url") or f"https://github.com/{fork_full_name}")
                record_audit(
                    "success",
                    {"fork_full_name": fork_full_name, "fork_url": fork_url, "created": False},
                )
                return {
                    "repository": canonical_upstream,
                    "fork": fork_full_name,
                    "url": fork_url,
                    "created": False,
                    "status": "already_exists",
                }
            raise ValueError(
                f"A repository named {repo_name} already exists in @{github_login}; "
                "it is not a fork of the requested upstream repository."
            )

        fork_created = True
        try:
            fork_data = await client.create_fork(upstream_owner, repo_name)
        except GitHubAPIError as exc:
            if exc.status_code != 422:
                raise
            # GitHub may reject a duplicate fork when a concurrent request
            # created it after our existence check. Re-read that exact fork.
            concurrent_fork = await client.get_repository(github_login, repo_name)
            parent = concurrent_fork.get("parent")
            parent_name = parent.get("full_name") if isinstance(parent, dict) else None
            if not (
                concurrent_fork.get("fork")
                and str(parent_name or "").casefold() == canonical_upstream.casefold()
            ):
                raise
            fork_data = concurrent_fork
            fork_created = False

        fork_full_name = str(fork_data.get("full_name") or "")
        fork_owner = fork_full_name.split("/", 1)[0] if "/" in fork_full_name else ""
        if not fork_full_name or fork_owner.casefold() != github_login.casefold():
            raise RuntimeError("GitHub did not confirm a fork owned by the authenticated account.")
        fork_url = str(fork_data.get("html_url") or f"https://github.com/{fork_full_name}")
        record_audit(
            "success",
            {"fork_full_name": fork_full_name, "fork_url": fork_url, "created": fork_created},
        )
        return {
            "repository": canonical_upstream,
            "fork": fork_full_name,
            "url": fork_url,
            "created": fork_created,
            "status": "created" if fork_created else "already_exists",
        }
    except Exception as exc:
        session.rollback()
        record_audit("failed", {"error_type": type(exc).__name__})
        raise


class SubmissionInProgressError(Exception):
    """Raised when another worker currently owns the task's GitHub submission lease."""

    status_code = 409


def _claim_submission_attempt(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    patch_sha256: str,
    requested_branch: str,
) -> ContributionSubmissionAttempt:
    now = datetime.now(UTC)
    attempt = session.scalars(
        select(ContributionSubmissionAttempt)
        .where(ContributionSubmissionAttempt.task_id == task.id)
        .with_for_update()
    ).one_or_none()
    if attempt is not None and attempt.status == "in_progress" and attempt.lease_until is not None:
        lease_until = attempt.lease_until
        if lease_until.tzinfo is None:
            lease_until = lease_until.replace(tzinfo=UTC)
        if lease_until > now:
            raise SubmissionInProgressError(
                "Another worker is already submitting a pull request for this task."
            )

    if attempt is None:
        attempt = ContributionSubmissionAttempt(
            task_id=task.id,
            user_id=owner_id,
            status="in_progress",
            attempt_count=1,
            patch_sha256=patch_sha256,
            branch_name=requested_branch,
        )
        session.add(attempt)
    else:
        attempt.status = "in_progress"
        attempt.attempt_count += 1
        attempt.patch_sha256 = patch_sha256
        attempt.user_id = owner_id
        attempt.branch_name = attempt.branch_name or requested_branch
        attempt.last_error = None
    attempt.lease_until = now + timedelta(seconds=840)
    session.commit()
    session.refresh(attempt)
    return attempt


def _mark_submission_attempt_failed(
    session: Session,
    *,
    task_id: uuid.UUID,
    error: Exception,
) -> None:
    session.rollback()
    attempt = session.scalars(
        select(ContributionSubmissionAttempt).where(
            ContributionSubmissionAttempt.task_id == task_id
        )
    ).one_or_none()
    if attempt is None or attempt.status != "in_progress":
        return
    attempt.status = "failed"
    attempt.lease_until = None
    attempt.last_error = str(error)[:2000]
    session.commit()


def list_pull_requests(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[int, list[ContributionPullRequest]]:
    filters = [owned_by(ContributionPullRequest, owner_id)]
    total = session.scalar(
        select(func.count()).select_from(ContributionPullRequest).where(*filters)
    )
    statement = (
        select(ContributionPullRequest)
        .where(*filters)
        .order_by(ContributionPullRequest.created_at.desc(), ContributionPullRequest.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    return int(total or 0), list(session.scalars(statement))


def resolve_user_write_token(
    session: Session,
    *,
    owner_id: uuid.UUID | None,
    settings: Settings,
    cipher: TokenCipher | None,
) -> str:
    if owner_id is None:
        raise GitHubWriteAuthError(
            "Sign in with GitHub to authorize repository writes. A shared server token is not permitted."
        )
    cred = session.get(GitHubCredential, owner_id)
    if cred is None or cipher is None:
        raise GitHubWriteAuthError(
            "Sign in with GitHub again to authorize fork, branch, and draft PR writes."
        )
    try:
        return cipher.decrypt(cred.access_token_encrypted)
    except DecryptionError as exc:
        raise GitHubWriteAuthError(
            "Stored GitHub credential could not be decrypted; please reconnect GitHub."
        ) from exc


def _split_diff_by_file(diff_text: str) -> list[tuple[str | None, str | None, list[str]]]:
    """Return list of (old_path, new_path, hunk_lines) for each file in a unified diff."""
    entries: list[tuple[str | None, str | None, list[str]]] = []
    lines = split_lines(diff_text)
    idx = 0
    current_old: str | None = None
    current_new: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        nonlocal current_old, current_new, current_lines
        if current_old is not None or current_new is not None:
            entries.append((current_old, current_new, current_lines))
        current_old = None
        current_new = None
        current_lines = []

    while idx < len(lines):
        line = lines[idx]
        if line.startswith("--- ") and idx + 1 < len(lines) and lines[idx + 1].startswith("+++ "):
            flush()
            raw_old = line[4:].strip()
            raw_new = lines[idx + 1][4:].strip()
            current_old = (
                None if raw_old == "/dev/null" else raw_old.removeprefix("a/").removeprefix("b/")
            )
            current_new = (
                None if raw_new == "/dev/null" else raw_new.removeprefix("b/").removeprefix("a/")
            )
            idx += 2
            continue
        if line.startswith(("@@", "+", "-", " ")):
            current_lines.append(line)
        idx += 1
    flush()
    return entries


def apply_unified_diff_in_memory(original_text: str | None, diff_lines: list[str]) -> str | None:
    """Apply a single file's unified diff hunks in memory without spawning git."""
    if all(not line.startswith("@@") for line in diff_lines):
        # Compact hunkless diff fallback: append '+' lines cleanly onto original lines.
        base_lines = split_lines(original_text) if original_text is not None else []
        removals = {line[1:] for line in diff_lines if line.startswith("-")}
        additions = [line[1:] for line in diff_lines if line.startswith("+")]
        kept = [ln for ln in base_lines if ln not in removals]
        return "\n".join([*kept, *additions]) + ("\n" if kept or additions else "")

    source = split_lines(original_text) if original_text is not None else []
    result: list[str] = []
    cursor = 0
    idx = 0
    while idx < len(diff_lines):
        line = diff_lines[idx]
        match = _HUNK_RE.match(line)
        if not match:
            idx += 1
            continue
        old_start = max(int(match.group(1)) - 1, 0)
        while cursor < old_start and cursor < len(source):
            result.append(source[cursor])
            cursor += 1
        idx += 1
        while idx < len(diff_lines) and not _HUNK_RE.match(diff_lines[idx]):
            hline = diff_lines[idx]
            if hline.startswith(" "):
                if cursor < len(source):
                    result.append(source[cursor])
                    cursor += 1
            elif hline.startswith("-"):
                if cursor < len(source):
                    cursor += 1
            elif hline.startswith("+"):
                result.append(hline[1:])
            idx += 1
    while cursor < len(source):
        result.append(source[cursor])
        cursor += 1
    return "\n".join(result) + ("\n" if result else "")


async def create_draft_pull_request(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    payload: CreatePullRequestRequest,
    client: GitHubClient,
) -> ContributionPullRequest:
    """Create the task's single fork branch commit + draft PR.

    Lock the task row before checking the unique PR record. On PostgreSQL this serializes
    concurrent submit attempts for the same task, so two requests cannot both pass the
    duplicate check and publish separate upstream PRs. The unique task_id constraint remains
    the final database-level invariant.
    """
    locked_task = session.scalars(
        select(ContributionTask)
        .where(
            ContributionTask.id == task.id,
            owned_by(ContributionTask, owner_id),
        )
        .with_for_update()
    ).one_or_none()
    if locked_task is None:
        raise ApprovalRequiredError("Contribution task is no longer available to this user.")
    task = locked_task

    if owner_id is None or not has_public_repository_write_scope(session, owner_id):
        raise GitHubWriteAuthError(
            "Reconnect GitHub and grant the public_repo permission before submitting contribution PRs."
        )

    existing = get_pull_request_for_task(session, task.id, owner_id=owner_id)
    if existing is not None:
        raise DuplicatePullRequestError(existing)

    if task.state != "approved":
        raise ApprovalRequiredError(
            f"Explicit human approval is required before GitHub writes (state: '{task.state}')."
        )

    patch = task.patch_metadata or {}
    diff_text = str(patch.get("diff_text", ""))
    expected_sha = str(patch.get("patch_sha256", ""))
    artifact_rows = list(
        session.scalars(
            select(ContributionPatchArtifact)
            .where(
                ContributionPatchArtifact.task_id == task.id,
                ContributionPatchArtifact.user_id == owner_id,
            )
            .order_by(ContributionPatchArtifact.path.asc())
        )
    )
    if (not diff_text and not artifact_rows) or not expected_sha:
        raise ApprovalRequiredError("Task has no validated patch metadata.")

    plan = task.execution_plan or {}
    scope = task.scope_controls or {}
    allowed_paths = list(scope.get("allowed_paths") or plan.get("files_likely_to_change") or [])
    protected_paths = list(plan.get("files_must_not_change") or [])
    try:
        verified_artifacts = validate_patch_artifacts(
            [
                {
                    "path": row.path,
                    "media_type": row.media_type,
                    "content_base64": row.content_base64,
                    "sha256": row.sha256,
                }
                for row in artifact_rows
            ],
            allowed_paths=allowed_paths,
            protected_paths=protected_paths,
        )
        artifact_manifest = [
            {key: item[key] for key in ("path", "sha256", "media_type", "size_bytes")}
            for item in verified_artifacts
        ]
        if artifact_manifest != sorted(
            patch.get("artifacts") or [], key=lambda item: str(item.get("path") or "")
        ):
            raise ScopeViolationError(
                "Stored image artifact manifest differs from approved patch metadata."
            )
        parse_and_validate_patch(
            diff_text,
            allowed_paths=allowed_paths,
            protected_paths=protected_paths or None,
            artifacts=verified_artifacts,
        )
    except Exception as exc:
        raise ApprovalRequiredError(
            "Stored patch artifacts failed scope or integrity verification."
        ) from exc

    approval = get_latest_approval(session, task.id)
    if (
        approval is None
        or approval.decision != "approved"
        or not approval.patch_sha256
        or (approval.user_id is not None and owner_id is not None and approval.user_id != owner_id)
        or not hmac.compare_digest(approval.patch_sha256, expected_sha)
        or not verify_patch_digest(diff_text, approval.patch_sha256, verified_artifacts)
    ):
        raise ApprovalRequiredError(
            "Latest approval record is missing, belongs to another user, or does not match the current patch SHA-256."
        )

    owner_name, repo_name = task.repository_full_name.split("/", 1)
    repo_info = await client.get_repository(owner_name, repo_name)
    if repo_info.get("archived") or repo_info.get("disabled"):
        raise ScopeViolationError("Target repository is archived or disabled.")
    base_branch = payload.base_branch or str(repo_info.get("default_branch") or "main")

    raw_branch = payload.branch_name or f"oss-ai/task-{str(task.id)[:8]}"
    branch_name = (
        _BRANCH_SAFE_RE.sub("-", raw_branch).strip("-/") or f"oss-ai/task-{str(task.id)[:8]}"
    )

    attempt = _claim_submission_attempt(
        session,
        task=task,
        owner_id=owner_id,
        patch_sha256=expected_sha,
        requested_branch=branch_name,
    )
    branch_name = attempt.branch_name
    try:
        # Persist the submission intent before any remote GitHub write. This gives a
        # retry a durable record to reconcile after worker/process failure.
        actor = actor_label(owner_id)
        record_audit_event(
            session,
            task=task,
            event_type="github_submission_started",
            from_state=task.state,
            to_state=task.state,
            actor=actor,
            user_id=owner_id,
            details={
                "branch": branch_name,
                "base_branch": base_branch,
                "patch_sha256": expected_sha,
                "pinned_commit_sha": task.pinned_commit_sha,
            },
        )
        session.commit()

        fork_data = await client.create_fork(owner_name, repo_name)
        fork_full_name = str(fork_data.get("full_name") or task.repository_full_name)
        attempt.fork_full_name = fork_full_name
        session.commit()
        fork_owner, fork_repo = fork_full_name.split("/", 1)
        head_ref = f"{fork_owner}:{branch_name}"

        # A previous attempt may have created the upstream PR but failed before the
        # local database transaction committed. Recover that exact PR instead of
        # creating another branch or PR.
        created_pr = await client.find_pull_request_by_head(owner_name, repo_name, head_ref)
        if created_pr is None:
            # If a branch exists without a PR, it may contain a partial patch from a
            # failed write sequence. Never apply the patch twice to that branch; use a
            # fresh deterministic recovery branch based on the same pinned commit.
            if await client.branch_exists(fork_owner, fork_repo, branch_name):
                recovery_branch = None
                for recovery_index in range(1, 21):
                    candidate = f"{branch_name[:90]}-recovery-{recovery_index}"
                    if not await client.branch_exists(fork_owner, fork_repo, candidate):
                        recovery_branch = candidate
                        break
                if recovery_branch is None:
                    raise ScopeViolationError(
                        "Could not allocate a clean recovery branch for this task."
                    )
                branch_name = recovery_branch
                attempt.branch_name = branch_name
                session.commit()
                head_ref = f"{fork_owner}:{branch_name}"
                record_audit_event(
                    session,
                    task=task,
                    event_type="github_submission_recovery_branch_selected",
                    from_state=task.state,
                    to_state=task.state,
                    actor=actor,
                    user_id=owner_id,
                    details={"branch": branch_name, "previous_branch": raw_branch},
                )
                session.commit()

            await client.create_branch_ref(
                fork_owner,
                fork_repo,
                branch_name=branch_name,
                base_sha=task.pinned_commit_sha,
            )

            for old_path, new_path, hunk_lines in _split_diff_by_file(diff_text):
                commit_msg = f"fix: {payload.title[:72]}"
                if new_path is None and old_path is not None:
                    blob = await client.get_file_blob(
                        fork_owner, fork_repo, old_path, ref=branch_name
                    )
                    if blob is not None:
                        await client.delete_file_contents(
                            fork_owner,
                            fork_repo,
                            old_path,
                            branch=branch_name,
                            message=commit_msg,
                            sha=blob[1],
                        )
                    continue
                if new_path is None:
                    continue
                existing_blob = await client.get_file_blob(
                    fork_owner, fork_repo, new_path, ref=branch_name
                )
                original_text = existing_blob[0] if existing_blob is not None else None
                blob_sha = existing_blob[1] if existing_blob is not None else None
                updated_text = apply_unified_diff_in_memory(original_text, hunk_lines)
                if updated_text is not None:
                    await client.put_file_contents(
                        fork_owner,
                        fork_repo,
                        new_path,
                        branch=branch_name,
                        message=commit_msg,
                        content_text=updated_text,
                        sha=blob_sha,
                    )

            # Binary artifacts are committed from the exact base64 bytes that were
            # verified, included in the approval digest, and stored with this task.
            for artifact in verified_artifacts:
                existing_blob_sha = await client.get_file_sha(
                    fork_owner, fork_repo, artifact["path"], ref=branch_name
                )
                await client.put_file_contents_base64(
                    fork_owner,
                    fork_repo,
                    artifact["path"],
                    branch=branch_name,
                    message=f"fix: {payload.title[:72]}",
                    content_base64=artifact["content_base64"],
                    sha=existing_blob_sha,
                )

            issue_ref = (
                f"Closes #{task.issue_number}"
                if task.issue_number
                else f"Target: {task.github_url}"
            )
            pr_body = payload.body.strip() or (
                f"## Summary\n\n{payload.title}\n\n{issue_ref}\n\n"
                f"- **Pinned base SHA:** `{task.pinned_commit_sha}`\n"
                f"- **Patch SHA-256:** `{expected_sha}`\n"
                f"- **Authorization:** `{approval.actor}`\n\n"
                "> Opened as a **draft** pull request. Maintainers retain merge authority."
            )
            created_pr = await client.create_pull_request(
                owner_name,
                repo_name,
                title=payload.title,
                head=head_ref,
                base=base_branch,
                body=pr_body,
                draft=True,
            )
        else:
            # Use the actual remote head branch when reconciling an earlier submission.
            remote_head = created_pr.get("head") or {}
            branch_name = str(remote_head.get("ref") or branch_name)
            remote_repo = remote_head.get("repo") or {}
            fork_full_name = str(remote_repo.get("full_name") or fork_full_name)
            pr_body = str(created_pr.get("body") or payload.body or "")

    except Exception as exc:
        _mark_submission_attempt_failed(session, task_id=task.id, error=exc)
        raise

    pr_record = ContributionPullRequest(
        task_id=task.id,
        user_id=owner_id,
        approval_id=approval.id,
        repository_full_name=task.repository_full_name,
        fork_full_name=fork_full_name,
        branch_name=branch_name,
        pr_number=int(created_pr["number"]),
        pr_url=str(created_pr["html_url"]),
        title=str(created_pr.get("title") or payload.title),
        body=str(created_pr.get("body") or pr_body),
        patch_sha256=expected_sha,
        draft=bool(created_pr.get("draft", True)),
        pr_state=(
            "merged"
            if bool(created_pr.get("merged"))
            else "closed"
            if str(created_pr.get("state") or "open") == "closed"
            else "open"
        ),
        ci_status="pending",
        maintainer_outcome=(
            "merged"
            if bool(created_pr.get("merged"))
            else "closed"
            if str(created_pr.get("state") or "open") == "closed"
            else "pending"
        ),
        last_synced_at=datetime.now(UTC),
    )
    session.add(pr_record)
    session.flush()

    actor = actor_label(owner_id)
    if task.state != "completed":
        transition_task_state(
            session,
            task,
            "completed",
            event_type="draft_pr_created",
            actor=actor,
            user_id=owner_id,
            details={
                "pr_number": pr_record.pr_number,
                "pr_url": pr_record.pr_url,
                "fork": fork_full_name,
                "branch": branch_name,
                "patch_sha256": expected_sha,
                "draft": pr_record.draft,
                "reconciled_remote_pr": bool(created_pr.get("id")),
            },
        )
    else:
        record_audit_event(
            session,
            task=task,
            event_type="github_pr_reconciled",
            from_state=task.state,
            to_state=task.state,
            actor=actor,
            user_id=owner_id,
            details={"pr_number": pr_record.pr_number, "pr_url": pr_record.pr_url},
        )
    attempt.status = "completed"
    attempt.lease_until = None
    attempt.pr_number = pr_record.pr_number
    attempt.pr_url = pr_record.pr_url
    attempt.last_error = None
    session.commit()
    session.refresh(pr_record)
    return pr_record


async def create_task_discussion_comment(
    session: Session,
    *,
    task: ContributionTask,
    owner_id: uuid.UUID | None,
    body: str,
    client: GitHubClient,
    pull_request_number: int | None = None,
) -> dict[str, Any]:
    """Post a user-requested comment only to the task's issue or its recorded PR.

    This is an audited, task-scoped GitHub write. It deliberately does not accept an
    arbitrary repository or issue number from the caller.
    """
    locked_task = session.scalars(
        select(ContributionTask)
        .where(
            ContributionTask.id == task.id,
            owned_by(ContributionTask, owner_id),
        )
        .with_for_update()
    ).one_or_none()
    if locked_task is None:
        raise ApprovalRequiredError("Contribution task is no longer available to this user.")
    if owner_id is None or not has_public_repository_write_scope(session, owner_id):
        raise GitHubWriteAuthError(
            "Reconnect GitHub and grant the public_repo permission before posting comments."
        )
    normalized_body = body.strip()
    if not normalized_body or len(normalized_body) > 5000:
        raise ValueError("Comment body must contain 1 to 5000 characters.")

    target_type = "issue"
    target_number = locked_task.issue_number
    if pull_request_number is not None:
        recorded_pr = get_pull_request_for_task(session, locked_task.id, owner_id=owner_id)
        if recorded_pr is None or recorded_pr.pr_number != pull_request_number:
            raise ApprovalRequiredError(
                "PR comments are limited to the pull request recorded for this task."
            )
        target_type = "pull_request"
        target_number = recorded_pr.pr_number
    if target_number is None:
        raise ApprovalRequiredError(
            "This task has no issue or recorded pull request to comment on."
        )

    owner_name, repo_name = locked_task.repository_full_name.split("/", 1)
    target = await client.get_issue(owner_name, repo_name, target_number)
    is_pr = isinstance(target.get("pull_request"), dict)
    if (target_type == "pull_request" and not is_pr) or (target_type == "issue" and is_pr):
        raise ApprovalRequiredError("The GitHub discussion target does not match this task.")

    result = await client.create_issue_comment(
        owner_name, repo_name, target_number, body=normalized_body
    )
    comment_id = result.get("id")
    comment_url = result.get("html_url")
    record_audit_event(
        session,
        task=locked_task,
        event_type="github_discussion_comment_created",
        from_state=locked_task.state,
        to_state=locked_task.state,
        actor=actor_label(owner_id),
        user_id=owner_id,
        details={
            "target_type": target_type,
            "target_number": target_number,
            "comment_id": int(comment_id) if isinstance(comment_id, int) else None,
            "comment_sha256": hashlib.sha256(normalized_body.encode("utf-8")).hexdigest(),
            "comment_length": len(normalized_body),
        },
    )
    session.commit()
    return {
        "task_id": str(locked_task.id),
        "repository": locked_task.repository_full_name,
        "target_type": target_type,
        "target_number": target_number,
        "comment_id": comment_id,
        "comment_url": comment_url,
    }


async def sync_pull_request_status(
    session: Session,
    *,
    pr_record: ContributionPullRequest,
    task: ContributionTask | None,
    owner_id: uuid.UUID | None,
    client: GitHubClient,
) -> PullRequestResponse:
    owner_name, repo_name = pr_record.repository_full_name.split("/", 1)
    pr_data = await client.get_pull_request(owner_name, repo_name, pr_record.pr_number)
    merged = bool(pr_data.get("merged"))
    raw_state = str(pr_data.get("state") or "open").lower()
    head_sha = str((pr_data.get("head") or {}).get("sha") or "")

    if merged:
        pr_record.pr_state = "merged"
        pr_record.maintainer_outcome = "merged"
    elif raw_state == "closed":
        pr_record.pr_state = "closed"
        pr_record.maintainer_outcome = "closed"
    else:
        pr_record.pr_state = "open"
        pr_record.maintainer_outcome = "pending"
    pr_record.draft = bool(pr_data.get("draft", pr_record.draft))

    if head_sha:
        status_data = await client.get_combined_commit_status(owner_name, repo_name, head_sha)
        ci_raw = str(status_data.get("state") or "pending").lower()
        if ci_raw in {"success", "failure", "pending"}:
            pr_record.ci_status = ci_raw
        elif ci_raw == "error":
            pr_record.ci_status = "failure"
        else:
            pr_record.ci_status = "unknown"

    pr_record.last_synced_at = datetime.now(UTC)
    if task is not None:
        record_audit_event(
            session,
            task=task,
            event_type="pr_synced",
            from_state=task.state,
            to_state=task.state,
            actor=actor_label(owner_id),
            user_id=owner_id,
            details={
                "pr_number": pr_record.pr_number,
                "pr_state": pr_record.pr_state,
                "ci_status": pr_record.ci_status,
                "maintainer_outcome": pr_record.maintainer_outcome,
            },
        )
    session.commit()
    session.refresh(pr_record)
    return PullRequestResponse.model_validate(pr_record)


def serialize_pull_request(record: ContributionPullRequest | None) -> dict[str, Any] | None:
    if record is None:
        return None
    return PullRequestResponse.model_validate(record).model_dump(mode="json")
