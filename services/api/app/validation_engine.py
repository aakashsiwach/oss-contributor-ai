"""Stage 5 automated validation, secret scanning, and patch quality engine."""

import re
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.coding_agent import ScopeViolationError, parse_and_validate_patch, validate_patch_artifacts
from app.config import SandboxSettings
from app.models import ContributionPatchArtifact, ContributionTask
from app.patch_rebase import split_lines
from app.sandbox_http import SandboxUnavailableError
from app.sandbox_install import DependencyInstallError, changed_dependency_files
from app.sandbox_manager import (
    SandboxRunnerClient,
    create_workspace_record,
    finalize_workspace_record,
)
from app.sandbox_quota import enforce_sandbox_quota, record_sandbox_usage
from app.schemas import (
    SandboxResourceUsage,
    SecretFinding,
    StructuredTaskPlan,
    TaskScopeControls,
    ValidationCheckResult,
    ValidationReport,
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b")),
    ("github_fine_grained_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_header", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |)?PRIVATE KEY-----")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
)
_BEARER_HEADER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{12,}")


def contains_secret(text: str) -> bool:
    """Whether text holds a recognizable credential (bearer-style prose does not count)."""
    return any(pattern.search(text) for _, pattern in _SECRET_PATTERNS)


def redact_secrets(text: str) -> str:
    """Mask accidental credentials or bearer headers before persistence or display."""
    redacted = _BEARER_HEADER_RE.sub("Bearer [REDACTED]", text)
    for pattern_name, pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(f"[REDACTED:{pattern_name}]", redacted)
    return redacted


def scan_diff_for_secrets(diff_text: str) -> list[SecretFinding]:
    """Scan added lines in a unified diff for accidental secret leakage."""
    findings: list[SecretFinding] = []
    current_file = "<unknown>"
    line_num = 0
    for raw_line in split_lines(diff_text):
        if raw_line.startswith("+++ "):
            current_file = raw_line[4:].strip().removeprefix("b/").removeprefix("a/")
            continue
        if not raw_line.startswith("+") or raw_line.startswith("+++ "):
            continue
        line_num += 1
        added_content = raw_line[1:]
        for pattern_name, pattern in _SECRET_PATTERNS:
            if pattern.search(added_content):
                findings.append(
                    SecretFinding(
                        pattern_name=pattern_name,
                        file_path=current_file,
                        line_number=max(line_num, 1),
                        detail=f"Added line matches '{pattern_name}' secret pattern.",
                    )
                )
    return findings


def evaluate_patch_quality(
    *,
    diff_text: str,
    allowed_paths: list[str],
    protected_paths: list[str],
    artifacts: list[dict[str, Any]] | None = None,
) -> tuple[list[str], list[str], str]:
    """Verify scope, detect deleted tests / missing test additions, return patch SHA-256."""
    scope_findings: list[str] = []
    warnings: list[str] = []
    sha256 = ""

    try:
        meta = parse_and_validate_patch(
            diff_text,
            allowed_paths=allowed_paths,
            protected_paths=protected_paths,
            artifacts=artifacts,
        )
        sha256 = meta.patch_sha256
    except ScopeViolationError as exc:
        scope_findings.append(str(exc))
        return scope_findings, warnings, sha256

    added_or_modified_tests = False
    lines = split_lines(diff_text)
    deleted_tests = 0
    for idx, line in enumerate(lines):
        if line.startswith("+++ ") and line.strip() != "+++ /dev/null" and "test" in line.lower():
            added_or_modified_tests = True
        elif (
            line.startswith("--- ")
            and "test" in line.lower()
            and idx + 1 < len(lines)
            and lines[idx + 1].strip() == "+++ /dev/null"
        ):
            deleted_tests += 1
        elif line.startswith(("-def test_", "-test(")):
            warnings.append("Existing test case appears modified or deleted; inspect carefully.")
            break
    if not added_or_modified_tests:
        warnings.append(
            "No test files modified in patch; verify whether a regression test is required."
        )
    if deleted_tests and not added_or_modified_tests:
        scope_findings.append("Tests appear removed without replacement coverage.")

    if dependency_files := changed_dependency_files(meta.changed_files):
        warnings.append(
            f"The patch changes {', '.join(dependency_files)}, but checks run with the "
            "dependencies of the original commit."
        )

    if meta.added_lines + meta.deleted_lines > 400:
        warnings.append(
            f"Large diff ({meta.added_lines} added / {meta.deleted_lines} deleted lines); inspect for formatting churn."
        )

    return scope_findings, warnings, sha256


async def validate_task_patch(
    *,
    session: Session,
    task: ContributionTask,
    owner_id: Any,
    sandbox_settings: SandboxSettings,
    http_client: httpx.AsyncClient | None = None,
) -> ValidationReport:
    """Run static secret/scope checks plus isolated Stage 5 sandbox test validation."""
    patch = task.patch_metadata or {}
    diff_text = str(patch.get("diff_text", ""))
    artifact_rows = list(
        session.query(ContributionPatchArtifact)
        .filter(ContributionPatchArtifact.task_id == task.id)
        .order_by(ContributionPatchArtifact.path.asc())
        .all()
    )
    if not diff_text and not artifact_rows:
        raise ValueError("Task has no generated patch to validate.")

    scope = TaskScopeControls.model_validate(task.scope_controls)
    plan = StructuredTaskPlan.model_validate(task.execution_plan) if task.execution_plan else None
    allowed_paths = scope.allowed_paths or (plan.files_likely_to_change if plan else [])
    protected_paths = plan.files_must_not_change if plan else []
    commands = plan.validation_commands if plan else scope.required_validation_checks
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
    manifest = [
        {key: artifact[key] for key in ("path", "sha256", "media_type", "size_bytes")}
        for artifact in verified_artifacts
    ]
    if manifest != sorted(
        patch.get("artifacts") or [], key=lambda item: str(item.get("path") or "")
    ):
        raise ScopeViolationError(
            "Stored image artifacts do not match the approved patch manifest."
        )

    secret_findings = scan_diff_for_secrets(diff_text)
    scope_findings, quality_warnings, sha256 = evaluate_patch_quality(
        diff_text=diff_text,
        allowed_paths=allowed_paths,
        protected_paths=protected_paths,
        artifacts=verified_artifacts,
    )
    if not sha256:
        sha256 = str(patch.get("patch_sha256", ""))

    blocking_issues: list[str] = []
    if secret_findings:
        blocking_issues.append(
            f"Secret scanner flagged {len(secret_findings)} potential credential match(es)."
        )
    if scope_findings:
        blocking_issues.extend(scope_findings)

    enforce_sandbox_quota(session, owner_id=owner_id, settings=sandbox_settings)
    runner = SandboxRunnerClient(sandbox_settings, http_client=http_client)
    runtime_profile = "vercel-sandbox" if runner.provider_name == "vercel" else "runsc"
    workspace = create_workspace_record(
        session, task=task, owner_id=owner_id, runtime_profile=runtime_profile
    )
    checks: list[ValidationCheckResult] = []
    cleanup_verified = False
    usage = SandboxResourceUsage()
    logs_excerpt = ""
    execution_error = False
    sandbox_ref: str | None = None

    try:
        created = await runner.create_workspace(
            workspace_id=workspace.id,
            task_id=task.id,
            repository_full_name=task.repository_full_name,
            pinned_commit_sha=task.pinned_commit_sha,
            diff_text=diff_text,
            artifacts=verified_artifacts,
        )
        sandbox_ref = str(created.get("sandbox_ref") or workspace.id)
        workspace.limits = {
            **workspace.limits,
            "provider": runner.provider_name,
            "sandbox_ref": sandbox_ref,
        }
        run_out = await runner.run_validation_commands(
            workspace.id,
            commands=commands,
            sandbox_ref=sandbox_ref,
            apply_patch=bool(diff_text.strip()),
        )
        for item in run_out.get("checks", []):
            validated_check = ValidationCheckResult.model_validate(item)
            checks.append(
                validated_check.model_copy(
                    update={"output_excerpt": redact_secrets(validated_check.output_excerpt)}
                )
            )
        raw_usage = run_out.get("resource_usage") or {}
        usage = SandboxResourceUsage.model_validate(raw_usage)
        logs_excerpt = redact_secrets(str(run_out.get("logs_excerpt", "")))
    except DependencyInstallError as exc:
        execution_error = True
        # The failed install still used sandbox time, which counts against the quota.
        usage = SandboxResourceUsage.model_validate(exc.run_out.get("resource_usage") or {})
        logs_excerpt = redact_secrets(str(exc.run_out.get("logs_excerpt", "")))
        raise
    except Exception:
        execution_error = True
        raise
    finally:
        try:
            destroy_out = await runner.destroy_workspace(workspace.id, sandbox_ref=sandbox_ref)
            cleanup_verified = bool(destroy_out.get("cleanup_verified", True))
        except (SandboxUnavailableError, httpx.HTTPError, ValueError):
            cleanup_verified = False
        failed_checks = [c for c in checks if c.status in {"failed", "error"}]
        final_status = "failed" if (execution_error or failed_checks) else "completed"
        final_exit_code = (
            failed_checks[0].exit_code if failed_checks else (None if execution_error else 0)
        )
        finalize_workspace_record(
            session,
            workspace,
            status=final_status,
            cleanup_verified=cleanup_verified,
            exit_code=final_exit_code,
            resource_usage=usage.model_dump(mode="json"),
            logs_excerpt=logs_excerpt,
        )
        record_sandbox_usage(
            session,
            owner_id=owner_id,
            workspace_id=workspace.id,
            provider=runner.provider_name,
            active_cpu_ms=usage.cpu_ms,
            wall_duration_ms=usage.wall_seconds * 1000,
            memory_mb=usage.peak_memory_mb,
            telemetry_source="provider_reported" if usage.cpu_ms > 0 else "estimated",
        )

    blocking_issues.extend(
        f"Check '{chk.command}' failed (exit code {chk.exit_code})."
        for chk in checks
        if chk.status in {"failed", "error"}
    )
    if not cleanup_verified:
        blocking_issues.append("Sandbox workspace cleanup could not be verified.")

    if blocking_issues:
        overall = "failed"
    elif not checks or any(chk.status == "skipped" for chk in checks):
        # Never claim passed when no commands ran or checks were skipped.
        overall = "incomplete"
    else:
        overall = "passed"

    return ValidationReport(
        overall_status=overall,
        patch_sha256=sha256,
        checks=checks,
        secret_findings=secret_findings,
        scope_findings=scope_findings,
        quality_warnings=quality_warnings,
        blocking_issues=blocking_issues,
        workspace_id=workspace.id,
        cleanup_verified=cleanup_verified,
        resource_usage=usage,
        validated_at=datetime.now(UTC),
    )
