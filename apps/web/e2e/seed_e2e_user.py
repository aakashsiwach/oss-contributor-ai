"""Seed only the E2E GitHub identity; the browser test completes AI setup via API."""

from app.db import create_db_engine, create_session_factory
from app.models import User


def main() -> None:
    from app.config import load_settings

    settings = load_settings()
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        with session_factory() as session:
            session.add(
                User(
                    github_user_id=9001,
                    github_login="e2e-user",
                    access_status="approved",
                )
            )
            session.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
