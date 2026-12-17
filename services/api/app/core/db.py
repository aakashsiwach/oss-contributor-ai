"""Database engine, session management, and declarative base.

PostgreSQL (for example Neon) is the supported production database. SQLite URLs are
accepted for local experiments and are used by the test suite.
"""

from collections.abc import Iterator

from fastapi import HTTPException, Request
from sqlalchemy import Engine, MetaData, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

POSTGRES_DRIVER_PREFIX = "postgresql+psycopg://"
DATABASE_NOT_CONFIGURED_DETAIL = (
    "Saved opportunities are unavailable because the database is not configured."
)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class DatabaseConfigError(ValueError):
    """Raised when DATABASE_URL is present but unusable. Never includes the URL itself."""


def normalize_database_url(raw_url: str) -> str:
    """Map common PostgreSQL URL forms (Neon, Heroku-style) onto the psycopg 3 driver."""
    url = raw_url.strip()
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return POSTGRES_DRIVER_PREFIX + url[len(prefix) :]
    if url.startswith((POSTGRES_DRIVER_PREFIX, "sqlite")):
        return url
    raise DatabaseConfigError(
        "DATABASE_URL must be a PostgreSQL URL (postgresql://...) or a SQLite URL (sqlite:///...)."
    )


def create_db_engine(raw_url: str) -> Engine:
    """Create a pooled engine. Connections are health-checked before use."""
    url = normalize_database_url(raw_url)
    if url.startswith("sqlite"):
        return create_engine(
            url,
            pool_pre_ping=True,
            connect_args={"check_same_thread": False},
        )
    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=10,
        # Serverless Postgres providers close idle connections; recycle before that happens.
        pool_recycle=300,
        connect_args={"connect_timeout": 10},
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session.

    Uncommitted work is rolled back when the session closes, including on errors.
    """
    factory: sessionmaker[Session] | None = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail=DATABASE_NOT_CONFIGURED_DETAIL)
    with factory() as session:
        yield session
