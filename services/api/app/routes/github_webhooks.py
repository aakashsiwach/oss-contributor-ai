"""Signed GitHub webhook intake for repository-scoped automation.

Webhook deliveries are authenticated, deduplicated, and converted into durable jobs.
The handler never executes code or writes to GitHub synchronously.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import job_queue
from app.models import (
    GitHubRepositoryAutomation,
    GitHubWebhookDelivery,
)

router = APIRouter(prefix="/api/v1/webhooks/github", tags=["github-webhooks"])
MAX_WEBHOOK_BODY_BYTES = 1_048_576
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def _valid_signature(body: bytes, signature: str, secret: str) -> bool:
    if not signature.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def _repository_name(payload: dict[str, Any]) -> str | None:
    repository = payload.get("repository")
    full_name = repository.get("full_name") if isinstance(repository, dict) else None
    if not isinstance(full_name, str) or not _REPOSITORY.fullmatch(full_name):
        return None
    return full_name


def _issue_requires_manual_triage(issue: dict[str, Any]) -> bool:
    """Keep questions, duplicates and security disclosures out of autonomous coding."""
    labels = issue.get("labels") if isinstance(issue.get("labels"), list) else []
    label_names = {
        str(label.get("name") or "").strip().casefold()
        for label in labels
        if isinstance(label, dict)
    }
    manual_labels = {
        "question",
        "questions",
        "duplicate",
        "security",
        "vulnerability",
        "cve",
        "bug bounty",
        "support",
        "needs-triage",
    }
    if label_names & manual_labels:
        return True
    title = str(issue.get("title") or "").casefold()
    sensitive_terms = ("security vulnerability", "responsible disclosure", "cve-", "exploit report")
    return any(term in title for term in sensitive_terms)


def _queue_delivery_jobs(
    session: Session,
    *,
    delivery_id: str,
    event_name: str,
    action: str | None,
    payload: dict[str, Any],
    repository_full_name: str,
) -> list[str]:
    automations = list(
        session.scalars(
            select(GitHubRepositoryAutomation).where(
                GitHubRepositoryAutomation.repository_full_name == repository_full_name
            )
        )
    )
    queued: list[str] = []
    for policy in automations:
        if event_name == "workflow_run":
            run = payload.get("workflow_run")
            if (
                not policy.ci_failure_enabled
                or not isinstance(run, dict)
                or action != "completed"
                or run.get("conclusion") != "failure"
                or run.get("head_branch") != policy.default_branch
            ):
                continue
            job, _ = job_queue.enqueue_job(
                session,
                owner_id=policy.user_id,
                job_type="ci_health_scan",
                payload={
                    "trigger": "github_webhook",
                    "repository_full_name": repository_full_name,
                    "workflow_run_id": run.get("id"),
                    "head_sha": run.get("head_sha"),
                    "branch": run.get("head_branch"),
                },
                idempotency_key=f"github-webhook:{delivery_id}:{policy.user_id}:ci",
                max_attempts=3,
            )
            queued.append(str(job.id))
        elif event_name == "issues" and action in {"opened", "reopened"}:
            issue = payload.get("issue")
            if (
                not policy.issue_automation_enabled
                or not isinstance(issue, dict)
                or issue.get("pull_request")
                or issue.get("state") != "open"
                or _issue_requires_manual_triage(issue)
                or not isinstance(issue.get("number"), int)
                or not isinstance(issue.get("html_url"), str)
            ):
                continue
            title = str(issue.get("title") or "GitHub issue")[:100]
            job, _ = job_queue.enqueue_job(
                session,
                owner_id=policy.user_id,
                job_type="scheduled_discovery",
                payload={
                    "query": title,
                    "repository": repository_full_name,
                    "limit": 10,
                    "max_tasks": 1,
                    "selected_issue_urls": [issue["html_url"]],
                },
                idempotency_key=f"github-webhook:{delivery_id}:{policy.user_id}:issue",
                max_attempts=3,
            )
            queued.append(str(job.id))
    return queued


@router.post("", status_code=status.HTTP_202_ACCEPTED)
async def receive_github_webhook(request: Request) -> dict[str, Any]:
    secret = os.getenv("GITHUB_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="GitHub webhook signing is not configured.")
    # Bound request memory use even when Content-Length is absent or misleading.
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length header.") from None
        if declared_length < 0 or declared_length > MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="GitHub webhook payload is too large.")

    chunks: list[bytes] = []
    body_size = 0
    async for chunk in request.stream():
        body_size += len(chunk)
        if body_size > MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(status_code=413, detail="GitHub webhook payload is too large.")
        chunks.append(chunk)
    body = b"".join(chunks)
    signature = request.headers.get("x-hub-signature-256", "")
    if not _valid_signature(body, signature, secret):
        raise HTTPException(status_code=401, detail="Invalid GitHub webhook signature.")

    delivery_id = request.headers.get("x-github-delivery", "").strip()
    event_name = request.headers.get("x-github-event", "").strip()
    if not delivery_id or len(delivery_id) > 100 or not event_name or len(event_name) > 80:
        raise HTTPException(status_code=400, detail="Missing or invalid GitHub delivery headers.")
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Webhook body must be valid JSON.") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Webhook body must be a JSON object.")

    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        raise HTTPException(status_code=503, detail="Webhook persistence is unavailable.")
    repository = _repository_name(payload)
    action = payload.get("action") if isinstance(payload.get("action"), str) else None

    with session_factory() as session:
        existing = session.scalars(
            select(GitHubWebhookDelivery).where(GitHubWebhookDelivery.delivery_id == delivery_id)
        ).one_or_none()
        if existing is not None:
            return {
                "status": "duplicate",
                "delivery_id": delivery_id,
                "queued_jobs": existing.queued_jobs,
            }

        installation = payload.get("installation")
        installation_id = (
            installation.get("id")
            if isinstance(installation, dict) and isinstance(installation.get("id"), int)
            else None
        )
        queued: list[str] = []
        if repository and event_name in {"workflow_run", "issues"}:
            queued = _queue_delivery_jobs(
                session,
                delivery_id=delivery_id,
                event_name=event_name,
                action=action,
                payload=payload,
                repository_full_name=repository,
            )
        receipt = GitHubWebhookDelivery(
            delivery_id=delivery_id,
            event_name=event_name,
            action=action,
            repository_full_name=repository,
            installation_id=installation_id,
            processing_status="accepted" if queued else "ignored",
            queued_jobs=queued,
        )
        session.add(receipt)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            duplicate = session.scalars(
                select(GitHubWebhookDelivery).where(
                    GitHubWebhookDelivery.delivery_id == delivery_id
                )
            ).one_or_none()
            return {
                "status": "duplicate",
                "delivery_id": delivery_id,
                "queued_jobs": duplicate.queued_jobs if duplicate else [],
            }

    return {
        "status": "accepted" if queued else "ignored",
        "delivery_id": delivery_id,
        "repository": repository,
        "queued_jobs": queued,
    }
