import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

OPPORTUNITY_TYPES = ("repository", "issue")


def utcnow() -> datetime:
    return datetime.now(UTC)


class SavedOpportunity(Base):
    """A GitHub repository or issue the user saved from discovery.

    ``github_id`` is GitHub's numeric id, which is unique per object type, so
    ``(opportunity_type, github_id)`` identifies a GitHub object and prevents duplicates.
    """

    __tablename__ = "saved_opportunities"
    __table_args__ = (
        UniqueConstraint("opportunity_type", "github_id"),
        CheckConstraint(
            "opportunity_type IN ('repository', 'issue')",
            name="opportunity_type",
        ),
        CheckConstraint(
            "(opportunity_type = 'issue' AND issue_number IS NOT NULL)"
            " OR (opportunity_type = 'repository' AND issue_number IS NULL)",
            name="issue_number_matches_type",
        ),
        Index(None, "created_at"),
        Index(None, "repository_full_name"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    opportunity_type: Mapped[str] = mapped_column(String(20))
    github_id: Mapped[int] = mapped_column(BigInteger)
    github_url: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(500))
    repository_full_name: Mapped[str] = mapped_column(String(150))
    issue_number: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str | None] = mapped_column(String(100))
    labels: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=list,
        server_default=text("'[]'"),
    )
    state: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )
