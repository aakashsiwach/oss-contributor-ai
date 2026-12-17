import logging
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app import agent_profile_store  # noqa: F401 (registers profile/run tables)
from app.ai_provider_store import UserAIProvider  # noqa: F401 (registers provider table)
from app.config import Settings, load_settings
from app.crypto import TokenCipher
from app.db import create_db_engine, create_session_factory
from app.e2e_model_transport import create_e2e_model_transport
from app.errors import MaxBodySizeMiddleware, UnhandledErrorMiddleware, database_error_handler
from app.github_client import build_timeout
from app.mcp_server import build_mcp_app
from app.rate_limit import RateLimitMiddleware, build_redis_client, mark_redis_unavailable
from app.routes.admin_access import router as admin_access_router
from app.routes.ai_agents import router as ai_agents_router
from app.routes.ai_providers import router as ai_providers_router
from app.routes.auth import router as auth_router
from app.routes.connected_github import router as connected_github_router
from app.routes.contexts import router as contexts_router
from app.routes.contributions import router as contributions_router
from app.routes.github import router as github_router
from app.routes.github_webhooks import router as github_webhooks_router
from app.routes.insights import router as insights_router
from app.routes.jobs import router as jobs_router
from app.routes.mcp import router as mcp_router
from app.routes.mcp_oauth import router as mcp_oauth_router
from app.routes.metrics import router as metrics_router
from app.routes.opportunities import router as opportunities_router
from app.routes.preferences import router as preferences_router
from app.routes.repository_automation import router as repository_automation_router
from app.routes.reviews import router as reviews_router
from app.routes.sandbox import router as sandbox_router
from app.routes.tasks import router as tasks_router
from app.sandbox_provider import select_sandbox_provider
from app.schemas import HealthResponse, ReadinessCheck, ReadinessResponse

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
    # Emit configuration presence only; never log credential values.
    logger.info(
        "Startup configuration checks: database=%s sandbox_provider=%s sandbox_url=%s sandbox_token=%s "
        "github_oauth=%s legacy_worker_bearer=%s redis=%s execution_mode=%s",
        "configured" if settings.database_url else "missing",
        settings.sandbox.effective_provider,
        "configured" if settings.sandbox.runner_url else "missing",
        "configured" if settings.sandbox.runner_token else "missing",
        "configured" if settings.auth.configured else "incomplete",
        "configured" if settings.worker_trigger_token else "missing",
        "configured" if settings.redis_url else "not_configured",
        settings.execution_mode,
    )
    engine = create_db_engine(settings.database_url) if settings.database_url else None
    if engine is None:
        logger.warning("DATABASE_URL is not set; saved-opportunity endpoints will return 503.")
    app.state.session_factory = create_session_factory(engine) if engine is not None else None
    redis_client = None
    app.state.redis_client = None
    app.state.redis_available = False
    if settings.redis_url:
        # Keep the reconnecting client attached even when the initial probe fails. The
        # rate limiter re-probes with backoff and, unless RATE_LIMIT_REQUIRE_REDIS=true,
        # serves process-local limits meanwhile instead of rejecting every request.
        try:
            redis_client = build_redis_client(settings.redis_url)
            app.state.redis_client = redis_client
            await redis_client.ping()
            app.state.redis_available = True
            logger.info("Redis connected; distributed rate limiting is enabled.")
        except Exception as exc:  # noqa: BLE001
            mark_redis_unavailable(app.state, settings.rate_limit, exc)
    else:
        logger.warning(
            "REDIS_URL is not configured; using explicitly local, per-process rate limits. "
            "This mode is not safe for multi-instance production deployments."
        )
    mcp_manager = getattr(app.state, "mcp_session_manager", None)
    try:
        async with httpx.AsyncClient(
            timeout=build_timeout(settings.github_timeout_seconds),
            follow_redirects=False,
        ) as client:
            app.state.http_client = client
            if mcp_manager is not None:
                async with mcp_manager.run():
                    yield
            else:
                yield
    finally:
        # The limiter may have rebuilt the client lazily; close whichever is attached.
        active_redis = getattr(app.state, "redis_client", None) or redis_client
        if active_redis is not None:
            await active_redis.aclose()
        if engine is not None:
            engine.dispose()


def _portal_access_denial(
    session_factory: sessionmaker[Session], session_token: str | None
) -> tuple[int, str] | None:
    """Return ``(status_code, detail)`` if the session may not use the portal, else ``None``.

    Synchronous by design (blocking DB I/O); callers on the event loop must run it in
    a worker thread. Returns plain values so no ORM object escapes its session.
    """
    from app.auth import resolve_session_user

    with session_factory() as db_session:
        user = resolve_session_user(db_session, session_token)
        if user is None:
            return 401, "Authentication required."
        if user.access_status == "approved":
            return None
        if user.access_status == "pending":
            return 403, "Portal access is pending owner approval."
        return 403, "Portal access was not approved."


def create_app() -> FastAPI:
    settings = load_settings()
    application = FastAPI(
        title="OSS Contributor AI API",
        version="0.1.0",
        description="API for discovering and managing open-source contribution opportunities.",
        lifespan=lifespan,
    )

    application.add_middleware(UnhandledErrorMiddleware)
    application.add_middleware(RateLimitMiddleware, settings=settings.rate_limit)
    application.add_middleware(MaxBodySizeMiddleware)
    application.state.settings = settings
    cors_origins = list(settings.cors_origins)
    if settings.auth.frontend_url and settings.auth.frontend_url not in cors_origins:
        cors_origins.append(settings.auth.frontend_url)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        # Session cookies need credentialed CORS; never combine credentials with "*".
        allow_credentials="*" not in cors_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
        expose_headers=[
            "Retry-After",
            "Location",
            "X-Request-ID",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
        ],
    )

    @application.middleware("http")
    async def portal_access_middleware(request: Request, call_next):
        # Protect every application API when AUTH_REQUIRED is enabled. OAuth bootstrap,
        # session introspection and health probes remain reachable for sign-in UX.
        path = request.url.path
        active_settings: Settings = getattr(request.app.state, "settings", settings)
        public_paths = {
            "/health",
            "/ready",
            "/api/v1/auth/config",
            "/api/v1/auth/me",
            "/api/v1/auth/session",
            "/api/v1/auth/github/login",
            "/api/v1/auth/github/callback",
            "/api/v1/auth/logout",
            # The worker endpoint is public only at the session layer; it still
            # requires a separate bearer secret.
            "/api/v1/jobs/worker-tick",
        }
        # Browser CORS preflights intentionally carry no session cookie. Let the
        # inner CORSMiddleware validate Origin, requested method, and headers before
        # the actual state-changing request is subject to portal authentication.
        is_cors_preflight = (
            request.method == "OPTIONS"
            and bool(request.headers.get("origin"))
            and bool(request.headers.get("access-control-request-method"))
        )
        if is_cors_preflight:
            return await call_next(request)

        if (
            active_settings.auth.auth_required
            and path.startswith("/api/v1/")
            and path not in public_paths
        ):
            session_factory = getattr(request.app.state, "session_factory", None)
            if session_factory is None:
                return JSONResponse(
                    {"detail": "Authentication database unavailable."}, status_code=503
                )
            from app.auth import SESSION_COOKIE

            # The lookup uses the synchronous SQLAlchemy session; run it in the
            # threadpool so a slow database never blocks the event loop.
            denial = await run_in_threadpool(
                _portal_access_denial, session_factory, request.cookies.get(SESSION_COOKIE)
            )
            if denial is not None:
                status_code, detail = denial
                return JSONResponse({"detail": detail}, status_code=status_code)
        return await call_next(request)

    @application.middleware("http")
    async def request_logging_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "http_request method=%s path=%s status=%s duration_ms=%s request_id=%s",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
            request_id,
        )
        return response

    application.add_exception_handler(SQLAlchemyError, database_error_handler)

    application.include_router(auth_router)
    application.include_router(ai_providers_router)
    application.include_router(ai_agents_router)
    application.include_router(admin_access_router)
    application.include_router(github_router)
    application.include_router(github_webhooks_router)
    application.include_router(connected_github_router)
    application.include_router(opportunities_router)
    application.include_router(contexts_router)
    application.include_router(tasks_router)
    application.include_router(reviews_router)
    application.include_router(contributions_router)
    application.include_router(preferences_router)
    application.include_router(repository_automation_router)
    application.include_router(jobs_router)
    application.include_router(insights_router)
    application.include_router(metrics_router)
    application.include_router(mcp_oauth_router)
    application.include_router(mcp_router)
    application.include_router(sandbox_router)

    mcp_asgi, mcp_manager = build_mcp_app(application)
    application.state.mcp_session_manager = mcp_manager
    application.mount("/mcp", mcp_asgi)

    @application.get("/health", tags=["health"], response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(status="ok", service="oss-contributor-api")

    @application.get("/ready", tags=["health"], response_model=ReadinessResponse)
    async def ready(request: Request) -> JSONResponse:
        app_settings: Settings = request.app.state.settings
        session_factory = getattr(request.app.state, "session_factory", None)
        db_check = ReadinessCheck(
            status="unconfigured",
            code="DATABASE_URL_MISSING",
            detail="DATABASE_URL is not configured; persistent workspace features are unavailable.",
        )
        db_failed = False
        if session_factory is not None:
            try:
                with session_factory() as db_session:
                    db_session.execute(text("SELECT 1"))
                db_check = ReadinessCheck(status="ok", code="DATABASE_HEALTHY")
            except SQLAlchemyError as exc:
                db_check = ReadinessCheck(
                    status="error",
                    code="DATABASE_UNREACHABLE",
                    detail=f"Database health check failed ({type(exc).__name__}).",
                )
                db_failed = True

        redis_client = getattr(request.app.state, "redis_client", None)
        redis_configured = bool(app_settings.redis_url)
        redis_available = False
        redis_check = ReadinessCheck(
            status="unconfigured",
            code="REDIS_URL_MISSING",
            detail="REDIS_URL is not configured; rate limiting uses process-local storage.",
        )
        if redis_configured:
            try:
                if redis_client is None:
                    raise ConnectionError("Redis client is not initialized.")
                await redis_client.ping()
                redis_available = True
                request.app.state.redis_available = True
                redis_check = ReadinessCheck(status="ok", code="REDIS_HEALTHY")
            except Exception as exc:  # noqa: BLE001
                mark_redis_unavailable(request.app.state, app_settings.rate_limit, exc)
                fallback = (
                    "Requests requiring distributed rate limiting will fail closed."
                    if app_settings.rate_limit.require_redis
                    else "The API is falling back to process-local rate limits."
                )
                redis_check = ReadinessCheck(
                    status="error",
                    code="REDIS_UNREACHABLE",
                    detail=f"Redis health check failed ({type(exc).__name__}). {fallback}",
                )

        sandbox_cfg = app_settings.sandbox
        if not sandbox_cfg.runner_url:
            sandbox_check = ReadinessCheck(
                status="unconfigured",
                code="SANDBOX_URL_MISSING",
                detail="SANDBOX_RUNNER_URL is missing; isolated execution is unavailable.",
            )
        elif not sandbox_cfg.runner_token:
            sandbox_check = ReadinessCheck(
                status="error",
                code="SANDBOX_TOKEN_MISSING",
                detail="SANDBOX_RUNNER_TOKEN is missing; the runner cannot be authenticated.",
            )
        else:
            try:
                sandbox_adapter = select_sandbox_provider(
                    sandbox_cfg,
                    http_client=getattr(request.app.state, "http_client", None),
                )
                runner_health = await sandbox_adapter.check_health()
                if (
                    runner_health.get("status") in {"degraded", "error"}
                    or runner_health.get("credentials_configured") is False
                ):
                    sandbox_check = ReadinessCheck(
                        status="error",
                        code="SANDBOX_PROVIDER_CREDENTIALS_MISSING",
                        detail=(
                            "Runner is reachable and authenticated, but its Vercel Sandbox credentials are incomplete. "
                            "Configure VERCEL_OIDC_TOKEN or VERCEL_TOKEN, VERCEL_PROJECT_ID and VERCEL_TEAM_ID on the runner service."
                        ),
                    )
                else:
                    sandbox_check = ReadinessCheck(status="ok", code="SANDBOX_HEALTHY")
            except Exception as exc:  # noqa: BLE001
                runner_code = getattr(exc, "code", None)
                if runner_code == "SANDBOX_AUTH_REJECTED":
                    code = "SANDBOX_AUTH_REJECTED"
                    detail = "Sandbox runner rejected SANDBOX_RUNNER_TOKEN."
                elif runner_code in {"SANDBOX_TIMEOUT", "SANDBOX_UNREACHABLE"}:
                    code = runner_code
                    detail = (
                        "Sandbox runner timed out during its health check."
                        if runner_code == "SANDBOX_TIMEOUT"
                        else "Sandbox runner health endpoint could not be reached; check URL, DNS, TLS and service availability."
                    )
                elif runner_code == "SANDBOX_RUNNER_TOKEN_MISSING":
                    code = runner_code
                    detail = "Sandbox runner is missing SANDBOX_RUNNER_TOKEN. Set the same token on the API and runner services."
                elif runner_code == "SANDBOX_ENDPOINT_NOT_FOUND":
                    code = runner_code
                    detail = "Sandbox URL responded, but the expected health endpoint was not found. Check SANDBOX_PROVIDER and SANDBOX_RUNNER_URL."
                elif runner_code == "SANDBOX_UPSTREAM_ERROR":
                    code = runner_code
                    detail = (
                        "Sandbox runner returned a server error. Check the runner deployment logs."
                    )
                else:
                    code = "SANDBOX_HEALTHCHECK_FAILED"
                    detail = f"Sandbox runner health check failed ({type(exc).__name__})."
                sandbox_check = ReadinessCheck(status="error", code=code, detail=detail)

        auth_cfg = app_settings.auth
        missing_auth_settings = [
            name
            for name, configured in (
                ("GITHUB_CLIENT_ID", auth_cfg.client_id),
                ("GITHUB_CLIENT_SECRET", auth_cfg.client_secret),
                ("GITHUB_OAUTH_REDIRECT_URI", auth_cfg.redirect_uri),
                ("FRONTEND_URL", auth_cfg.frontend_url),
                ("TOKEN_ENCRYPTION_KEY", auth_cfg.token_encryption_keys),
            )
            if not configured
        ]
        if not auth_cfg.auth_required:
            auth_check = ReadinessCheck(
                status="degraded",
                code="AUTHENTICATION_NOT_REQUIRED",
                detail=(
                    "AUTH_REQUIRED is false; application API routes are not protected by the "
                    "GitHub session requirement. Set AUTH_REQUIRED=true for the production workspace."
                ),
            )
        else:
            auth_check = ReadinessCheck(
                status="ok" if not missing_auth_settings else "unconfigured",
                code=None if not missing_auth_settings else "GITHUB_OAUTH_CONFIG_INCOMPLETE",
                detail=None
                if not missing_auth_settings
                else "GitHub OAuth is incomplete. Configure: "
                + ", ".join(missing_auth_settings)
                + ".",
            )

        # FreeLLMAPI credentials are stored per user, never as a shared process secret.
        # The signed-in user's live provider diagnostics are exposed by the AI provider API.
        ai_check = (
            ReadinessCheck(
                status="disabled",
                code="AI_MODE_DISABLED",
                detail="AI_MODE is disabled; deterministic workspace features remain available.",
            )
            if app_settings.execution_mode != "AI_MODE"
            else ReadinessCheck(
                status="unconfigured",
                code="AI_PROVIDER_USER_SCOPED",
                detail="The public readiness probe cannot inspect per-user credentials. Check this signed-in account under AI Agents & Models for live gateway, key and model diagnostics.",
            )
        )
        webhook_check = ReadinessCheck(
            status="ok",
            code=None,
            detail=(
                "The scheduled worker accepts a repository-bound GitHub Actions OIDC identity; "
                "WORKER_TRIGGER_TOKEN is optional for legacy bearer clients."
            ),
        )

        critical_checks = (
            db_check.status != "ok"
            or db_failed
            or (app_settings.rate_limit.require_redis and redis_configured and not redis_available)
            or (app_settings.auth.auth_required and auth_check.status != "ok")
        )
        degraded_checks = (
            sandbox_check.status != "ok"
            or (redis_configured and not redis_available)
            or auth_check.status != "ok"
            or webhook_check.status != "ok"
        )
        overall_status = (
            "not_ready" if critical_checks else "degraded" if degraded_checks else "ready"
        )
        payload = ReadinessResponse(
            status=overall_status,
            service="oss-contributor-api",
            database=db_check,
            sandbox=sandbox_check,
            auth=auth_check,
            redis=redis_check,
            ai_provider=ai_check,
            webhooks=webhook_check,
            sandbox_provider=sandbox_cfg.effective_provider,
            sandbox_configured=sandbox_check.status == "ok",
            free_tier_mode=app_settings.free_tier_mode,
        )
        return JSONResponse(
            status_code=503 if critical_checks else 200,
            content=payload.model_dump(mode="json"),
        )

    return application


app = create_app()
if os.getenv("E2E_MOCK_MODEL_PROVIDER", "").lower() == "true":
    if not str(app.state.settings.database_url).startswith("sqlite:///"):
        raise RuntimeError("E2E mock model transport is restricted to SQLite test databases.")
    app.state.model_http_transport = create_e2e_model_transport()
