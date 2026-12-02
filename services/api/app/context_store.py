"""Data access for repository inspection context bundles."""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from app.models import RepoContext, SavedOpportunity


class MissingOpportunityError(Exception):
    """Raised when a context request references a non-existent opportunity_id."""


def _opportunity_owned_by(owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    if owner_id is None:
        return SavedOpportunity.user_id.is_(None)
    return SavedOpportunity.user_id == owner_id


def _context_owned_by(owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    if owner_id is None:
        return RepoContext.user_id.is_(None)
    return RepoContext.user_id == owner_id


def create_repo_context(
    session: Session,
    *,
    opportunity_id: uuid.UUID | None,
    inspected: dict[str, Any],
    owner_id: uuid.UUID | None = None,
) -> RepoContext:
    if opportunity_id is not None:
        exists = session.scalars(
            select(SavedOpportunity).where(
                SavedOpportunity.id == opportunity_id,
                _opportunity_owned_by(owner_id),
            )
        ).one_or_none()
        if exists is None:
            raise MissingOpportunityError(f"Saved opportunity {opportunity_id} was not found.")

    context = RepoContext(
        user_id=owner_id,
        opportunity_id=opportunity_id,
        repository_full_name=inspected["repository_full_name"],
        github_url=inspected["github_url"],
        ref_requested=inspected["ref_requested"],
        commit_sha=inspected["commit_sha"],
        status=inspected["status"],
        trust_warning=inspected["trust_warning"],
        osv_status=inspected["osv_status"],
        detected_stack=inspected["detected_stack"].model_dump(mode="json"),
        repo_map=inspected["repo_map"].model_dump(mode="json"),
        project_docs=[doc.model_dump(mode="json") for doc in inspected["project_docs"]],
        dependencies=[dep.model_dump(mode="json") for dep in inspected["dependencies"]],
        vulnerabilities=[vuln.model_dump(mode="json") for vuln in inspected["vulnerabilities"]],
    )
    session.add(context)
    session.commit()
    session.refresh(context)
    return context


def list_repo_contexts(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
    repository_full_name: str | None = None,
    opportunity_id: uuid.UUID | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[int, list[RepoContext]]:
    filters = [_context_owned_by(owner_id)]
    if repository_full_name is not None:
        filters.append(RepoContext.repository_full_name == repository_full_name)
    if opportunity_id is not None:
        filters.append(RepoContext.opportunity_id == opportunity_id)

    total = session.scalar(select(func.count()).select_from(RepoContext).where(*filters))
    statement = (
        select(RepoContext)
        .where(*filters)
        .order_by(RepoContext.created_at.desc(), RepoContext.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    return int(total or 0), list(session.scalars(statement))


def get_repo_context(
    session: Session,
    context_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> RepoContext | None:
    statement = select(RepoContext).where(
        RepoContext.id == context_id,
        _context_owned_by(owner_id),
    )
    return session.scalars(statement).one_or_none()


def delete_repo_context(
    session: Session,
    context_id: uuid.UUID,
    *,
    owner_id: uuid.UUID | None = None,
) -> bool:
    context = get_repo_context(session, context_id, owner_id=owner_id)
    if context is None:
        return False
    session.delete(context)
    session.commit()
    return True
