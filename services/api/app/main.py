import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError

from app.config import Settings, load_settings
from app.crypto import TokenCipher
from app.db import create_db_engine, create_session_factory
from app.errors import MaxBodySizeMiddleware, UnhandledErrorMiddleware, database_error_handler
from app.github_client import build_timeout
from app.routes.auth import router as auth_router
from app.routes.contexts import router as contexts_router
from app.routes.github import router as github_router
from app.routes.opportunities import router as opportunities_router
from app.routes.sandbox import router as sandbox_router
from app.routes.tasks import router as tasks_router
from app.schemas import HealthResponse

logger = logging.getLogger(__name__)


class AuthConfigError(ValueError):
    """Raised at startup when sign-in settings are inconsistent."""


def build_token_cipher(settings: Settings) -> TokenCipher | None:
    """Validate sign-in configuration and return the token cipher, failing fast."""
    auth = settings.auth
    if auth.auth_required and not auth.configured:
        raise AuthConfigError(
            "AUTH_REQUIRED=true needs GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET, "
            "GITHUB_OAUTH_REDIRECT_URI, FRONTEND_URL and TOKEN_ENCRYPTION_KEY."
        )
    if auth.cookie_samesite == "none" and not auth.cookie_secure:
        raise AuthConfigError("SESSION_COOKIE_SAMESITE=none requires SESSION_COOKIE_SECURE=true.")
    if not auth.configured:
        logger.info("GitHub sign-in is not configured; /api/v1/auth/github/* returns 503.")
        return None
    return TokenCipher(auth.token_encryption_keys)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = getattr(app.state, "settings", None) or load_settings()
    app.state.token_cipher = build_token_cipher(settings)
    engine = create_db_engine(settings.database_url) if settings.database_url else None
    if engine is None:
        logger.warning("DATABASE_URL is not set; saved-opportunity endpoints will return 503.")
    app.state.session_factory = create_session_factory(engine) if engine is not None else None
    try:
        async with httpx.AsyncClient(
            timeout=build_timeout(settings.github_timeout_seconds),
            follow_redirects=False,
        ) as client:
            app.state.http_client = client
            yield
    finally:
        if engine is not None:
            engine.dispose()


def create_app() -> FastAPI:
    settings = load_settings()
    application = FastAPI(
        title="OSS Contributor AI API",
        version="0.1.0",
        description="API for discovering and managing open-source contribution opportunities.",
        lifespan=lifespan,
    )

    application.add_middleware(UnhandledErrorMiddleware)
    application.add_middleware(MaxBodySizeMiddleware)
    application.state.settings = settings
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        # Session cookies need credentialed CORS; never combine credentials with "*".
        allow_credentials="*" not in settings.cors_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["*"],
        expose_headers=["Retry-After", "Location"],
    )
    application.add_exception_handler(SQLAlchemyError, database_error_handler)

    application.include_router(auth_router)
    application.include_router(github_router)
    application.include_router(opportunities_router)
    application.include_router(contexts_router)
    application.include_router(tasks_router)
    application.include_router(sandbox_router)

    @application.get("/health", tags=["health"], response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="oss-contributor-api")

    return application


app = create_app()
