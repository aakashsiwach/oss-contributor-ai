"""Data access for saved opportunities. Route handlers stay free of SQL.

Every function is scoped to an owner: a user id, or ``None`` for the shared list used
while sign-in is not required. A record belonging to another owner behaves exactly
like a missing record.
"""

import uuid

from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import SavedOpportunity
from app.schemas import OpportunityCreate, OpportunityType


class DuplicateOpportunityError(Exception):
    """Raised when the GitHub object is already saved by the same owner."""

    def __init__(self, existing_id: uuid.UUID) -> None:
        super().__init__(f"Opportunity already saved as {existing_id}.")
        self.existing_id = existing_id


def _owned_by(owner_id: uuid.UUID | None) -> ColumnElement[bool]:
    if owner_id is None:
        return SavedOpportunity.user_id.is_(None)
    return SavedOpportunity.user_id == owner_id


def find_by_github_object(
    session: Session,
    opportunity_type: OpportunityType,
    github_id: int,
    *,
    owner_id: uuid.UUID | None = None,
) -> SavedOpportunity | None:
    statement = select(SavedOpportunity).where(
        _owned_by(owner_id),
        SavedOpportunity.opportunity_type == opportunity_type,
        SavedOpportunity.github_id == github_id,
    )
    return session.scalars(statement).one_or_none()


def create_opportunity(
    session: Session, data: OpportunityCreate, *, owner_id: uuid.UUID | None = None
) -> SavedOpportunity:
    """Persist a new opportunity or raise ``DuplicateOpportunityError``.

    The pre-check gives a fast, friendly answer; the unique index is the real guard
    against concurrent saves of the same GitHub object.
    """
    existing = find_by_github_object(
        session, data.opportunity_type, data.github_id, owner_id=owner_id
    )
    if existing is not None:
        raise DuplicateOpportunityError(existing.id)

    parsed = data.parsed_url
    opportunity = SavedOpportunity(
        user_id=owner_id,
        opportunity_type=data.opportunity_type,
        github_id=data.github_id,
        github_url=parsed.canonical_url,
        title=data.title,
        repository_full_name=parsed.repository_full_name,
        issue_number=parsed.issue_number,
        description=data.description,
        language=data.language,
        labels=list(data.labels),
        state=data.state,
    )
    session.add(opportunity)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        existing = find_by_github_object(
            session, data.opportunity_type, data.github_id, owner_id=owner_id
        )
        if existing is None:
            raise
        raise DuplicateOpportunityError(existing.id) from None
    session.refresh(opportunity)
    return opportunity


def list_opportunities(
    session: Session,
    *,
    owner_id: uuid.UUID | None = None,
    opportunity_type: OpportunityType | None = None,
    page: int = 1,
    per_page: int = 20,
) -> tuple[int, list[SavedOpportunity]]:
    """Return ``(total_count, page_items)``, newest first."""
    filters = [_owned_by(owner_id)]
    if opportunity_type is not None:
        filters.append(SavedOpportunity.opportunity_type == opportunity_type)

    total = session.scalar(select(func.count()).select_from(SavedOpportunity).where(*filters))
    statement = (
        select(SavedOpportunity)
        .where(*filters)
        .order_by(SavedOpportunity.created_at.desc(), SavedOpportunity.id.desc())
        .limit(per_page)
        .offset((page - 1) * per_page)
    )
    return int(total or 0), list(session.scalars(statement))


def get_opportunity(
    session: Session, opportunity_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> SavedOpportunity | None:
    statement = select(SavedOpportunity).where(
        SavedOpportunity.id == opportunity_id, _owned_by(owner_id)
    )
    return session.scalars(statement).one_or_none()


def delete_opportunity(
    session: Session, opportunity_id: uuid.UUID, *, owner_id: uuid.UUID | None = None
) -> bool:
    """Delete by id. Returns ``False`` when no such record exists for this owner.

    A single DELETE statement means concurrent deletes of the same id cannot both
    report success: exactly one affects a row.
    """
    result = session.execute(
        delete(SavedOpportunity).where(SavedOpportunity.id == opportunity_id, _owned_by(owner_id))
    )
    session.commit()
    return bool(result.rowcount)
