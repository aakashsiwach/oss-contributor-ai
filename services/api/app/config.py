import os
from dataclasses import dataclass, field

DEFAULT_CORS_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"
DEFAULT_GITHUB_API_URL = "https://api.github.com"
DEFAULT_GITHUB_OAUTH_URL = "https://github.com"
DEFAULT_GITHUB_TIMEOUT_SECONDS = 15.0
DEFAULT_LLM_TIMEOUT_SECONDS = 30.0
DEFAULT_SESSION_TTL_SECONDS = 7 * 24 * 3600
MIN_SESSION_TTL_SECONDS = 300
MAX_SESSION_TTL_SECONDS = 30 * 24 * 3600


@dataclass(frozen=True)
class ModelSettings:
    """Provider-neutral model settings. Secrets excluded from ``repr``."""

    openrouter_api_key: str | None = field(default=None, repr=False)
    ollama_base_url: str | None = None
    model_name: str = "deterministic-evidence"
    llm_timeout_seconds: float = DEFAULT_LLM_TIMEOUT_SECONDS

    @property
    def active_provider(self) -> str:
        if self.openrouter_api_key:
            return "openrouter"
        if self.ollama_base_url:
            return "ollama"
        return "deterministic-evidence"


@dataclass(frozen=True)
class SandboxSettings:
    """Isolated sandbox runner & coding agent control-plane configuration."""

    runner_url: str | None = None
    runner_token: str | None = field(default=None, repr=False)
    default_agent: str = "mini-swe-agent"
    openhands_runtime_url: str | None = None
    runner_timeout_seconds: float = 30.0
    provider: str = "auto"  # "auto" | "vercel" | "legacy"
    vercel_image: str = "vercel/sandbox/universal"
    monthly_cpu_limit_ms: int = 14_400_000  # 4h conservative Hobby breaker (< 5h Vercel cap)
    monthly_run_limit: int = 150
    per_user_monthly_run_limit: int = 30
    max_concurrent_sandboxes: int = 2
    max_session_timeout_seconds: int = 1800
    poll_interval_seconds: float = 1.5
    max_poll_seconds: float = 60.0
    install_timeout_seconds: int = 300
    free_tier_mode: bool = True

    @property
    def configured(self) -> bool:
        return bool(self.runner_url)

    @property
    def effective_provider(self) -> str:
        raw = self.provider.strip().lower()
        if raw in {"vercel", "legacy"}:
            return raw
        if self.runner_url:
            lowered = self.runner_url.lower()
            if "/vercel-sandbox" in lowered or "vercel.app" in lowered:
                return "vercel"
        return "legacy"


@dataclass(frozen=True)
class RateLimitSettings:
    """Sliding-window API rate limits per Threat T6."""

    enabled: bool = True
    read_per_minute: int = 180
    write_per_minute: int = 60
    heavy_per_minute: int = 20
    # Number of reverse proxies in front of the API that append to X-Forwarded-For.
    # 0 (default) ignores the header entirely and keys on the socket peer address, so
    # clients cannot pick their own bucket. Render's edge proxy counts as 1.
    trusted_proxy_hops: int = 0
    # Upper bound on tracked client buckets; least-recently-used buckets are evicted.
    max_tracked_clients: int = 50_000
    # When REDIS_URL is set but Redis is unreachable: False (default) degrades to
    # process-local buckets and logs a warning; True fails closed with 503 for every
    # path except health probes and the auth bootstrap endpoints.
    require_redis: bool = False
    # Minimum seconds between reconnect probes while Redis is unavailable.
    redis_retry_seconds: float = 30.0


@dataclass(frozen=True)
class AuthSettings:
    """GitHub sign-in configuration. Secrets are excluded from ``repr``."""

    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    redirect_uri: str | None = None
    frontend_url: str | None = None
    token_encryption_keys: tuple[str, ...] = field(default=(), repr=False)
    oauth_url: str = DEFAULT_GITHUB_OAUTH_URL
    # Public slug of the GitHub App used for sign-in (github.com/apps/<slug>). Only used
    # to build the "install the app" link; optional for OAuth Apps.
    github_app_slug: str | None = None
    session_ttl_seconds: int = DEFAULT_SESSION_TTL_SECONDS
    cookie_secure: bool = True
    cookie_samesite: str = "none"
    auth_required: bool = False
    require_user_approval: bool = False
    # Numeric GitHub user ids are immutable; logins can be renamed and re-registered,
    # so admin rights must never be keyed on a login.
    admin_github_user_ids: frozenset[int] = frozenset()

    @property
    def configured(self) -> bool:
        """True when every value needed for the sign-in flow is present."""
        return bool(
            self.client_id
            and self.client_secret
            and self.redirect_uri
            and self.frontend_url
            and self.token_encryption_keys
        )


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    cors_origins: list[str]
    github_api_url: str
    github_token: str | None
    github_timeout_seconds: float
    database_url: str | None = None
    auth: AuthSettings = field(default_factory=AuthSettings)
    model: ModelSettings = field(default_factory=ModelSettings)
    sandbox: SandboxSettings = field(default_factory=SandboxSettings)
    rate_limit: RateLimitSettings = field(default_factory=RateLimitSettings)
    free_tier_mode: bool = True
    execution_mode: str = "FREE_MODE"
    redis_url: str | None = field(default=None, repr=False)
    worker_trigger_token: str | None = field(default=None, repr=False)


def _parse_timeout(raw_value: str | None, default: float) -> float:
    if not raw_value:
        return default
    try:
        parsed = float(raw_value)
    except ValueError:
        return default
    if parsed <= 0 or parsed > 60:
        return default
    return parsed


def _parse_bool(raw_value: str | None, default: bool) -> bool:
    if raw_value is None or not raw_value.strip():
        return default
    return raw_value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_session_ttl(raw_value: str | None) -> int:
    if not raw_value:
        return DEFAULT_SESSION_TTL_SECONDS
    try:
        parsed = int(raw_value)
    except ValueError:
        return DEFAULT_SESSION_TTL_SECONDS
    return min(max(parsed, MIN_SESSION_TTL_SECONDS), MAX_SESSION_TTL_SECONDS)


def _parse_id_set(raw_value: str | None) -> frozenset[int]:
    """Parse a comma-separated list of positive integer ids, ignoring invalid entries."""
    ids: set[int] = set()
    for part in (raw_value or "").split(","):
        part = part.strip()
        if part.isdigit() and int(part) > 0:
            ids.add(int(part))
    return frozenset(ids)


def _optional(name: str) -> str | None:
    value = os.getenv(name, "").strip()
    return value or None


def load_auth_settings() -> AuthSettings:
    cookie_secure = _parse_bool(os.getenv("SESSION_COOKIE_SECURE"), True)
    # Browsers drop SameSite=None cookies without Secure, so plain-http development
    # defaults to Lax. An explicit "none" without Secure still fails at startup.
    default_samesite = "none" if cookie_secure else "lax"
    samesite = os.getenv("SESSION_COOKIE_SAMESITE", "").strip().lower() or default_samesite
    if samesite not in {"lax", "strict", "none"}:
        samesite = "lax"
    raw_keys = os.getenv("TOKEN_ENCRYPTION_KEY", "")
    keys = tuple(key.strip() for key in raw_keys.split(",") if key.strip())
    frontend_url = _optional("FRONTEND_URL")
    oauth_url = (_optional("GITHUB_OAUTH_URL") or DEFAULT_GITHUB_OAUTH_URL).rstrip("/")
    return AuthSettings(
        client_id=_optional("GITHUB_CLIENT_ID"),
        client_secret=_optional("GITHUB_CLIENT_SECRET"),
        redirect_uri=_optional("GITHUB_OAUTH_REDIRECT_URI"),
        frontend_url=frontend_url.rstrip("/") if frontend_url else None,
        token_encryption_keys=keys,
        oauth_url=oauth_url,
        github_app_slug=_optional("GITHUB_APP_SLUG"),
        session_ttl_seconds=_parse_session_ttl(os.getenv("SESSION_TTL_SECONDS")),
        cookie_secure=cookie_secure,
        cookie_samesite=samesite,
        auth_required=_parse_bool(os.getenv("AUTH_REQUIRED"), False),
        require_user_approval=_parse_bool(os.getenv("REQUIRE_USER_APPROVAL"), True),
        admin_github_user_ids=_parse_id_set(os.getenv("ADMIN_GITHUB_USER_IDS")),
    )


def load_execution_mode() -> str:
    """Return the explicit deterministic or optional AI execution mode."""
    raw_mode = _optional("EXECUTION_MODE")
    if raw_mode is not None:
        normalized = raw_mode.upper()
        return normalized if normalized in {"FREE_MODE", "AI_MODE"} else "FREE_MODE"
    return "AI_MODE" if _parse_bool(os.getenv("AI_ENABLED"), False) else "FREE_MODE"


def load_model_settings() -> ModelSettings:
    openrouter_key = _optional("OPENROUTER_API_KEY")
    ollama_url = _optional("OLLAMA_BASE_URL")
    model_name = _optional("LLM_MODEL")
    if model_name is None:
        if openrouter_key:
            model_name = "anthropic/claude-3.5-sonnet"
        elif ollama_url:
            model_name = "qwen2.5-coder"
        else:
            model_name = "deterministic-evidence"
    return ModelSettings(
        openrouter_api_key=openrouter_key,
        ollama_base_url=ollama_url.rstrip("/") if ollama_url else None,
        model_name=model_name,
        llm_timeout_seconds=_parse_timeout(
            os.getenv("LLM_TIMEOUT_SECONDS"),
            DEFAULT_LLM_TIMEOUT_SECONDS,
        ),
    )


def _parse_int(raw_value: str | None, default: int, *, minimum: int, maximum: int) -> int:
    if not raw_value:
        return default
    try:
        parsed = int(raw_value)
    except ValueError:
        return default
    return min(max(parsed, minimum), maximum)


def load_sandbox_settings() -> SandboxSettings:
    runner_url = _optional("SANDBOX_RUNNER_URL")
    runner_token = _optional("SANDBOX_RUNNER_TOKEN")
    default_agent = (_optional("CODING_AGENT_DEFAULT") or "mini-swe-agent").lower()
    if default_agent not in {"mini-swe-agent", "openhands"}:
        default_agent = "mini-swe-agent"
    openhands_url = _optional("OPENHANDS_RUNTIME_URL")
    provider = (_optional("SANDBOX_PROVIDER") or "auto").lower()
    if provider not in {"auto", "vercel", "legacy"}:
        provider = "auto"
    vercel_image = _optional("VERCEL_SANDBOX_IMAGE") or "vercel/sandbox/universal"
    free_tier_mode = _parse_bool(os.getenv("FREE_TIER_MODE"), True)
    return SandboxSettings(
        runner_url=runner_url.rstrip("/") if runner_url else None,
        runner_token=runner_token,
        default_agent=default_agent,
        openhands_runtime_url=openhands_url.rstrip("/") if openhands_url else None,
        runner_timeout_seconds=_parse_timeout(
            os.getenv("SANDBOX_RUNNER_TIMEOUT_SECONDS"),
            30.0,
        ),
        provider=provider,
        vercel_image=vercel_image,
        monthly_cpu_limit_ms=_parse_int(
            os.getenv("SANDBOX_MONTHLY_CPU_LIMIT_MS"),
            14_400_000,
            minimum=60_000,
            maximum=14_400_000 if free_tier_mode else 18_000_000,
        ),
        monthly_run_limit=_parse_int(
            os.getenv("SANDBOX_MONTHLY_RUN_LIMIT"),
            150,
            minimum=1,
            maximum=150 if free_tier_mode else 5000,
        ),
        per_user_monthly_run_limit=_parse_int(
            os.getenv("SANDBOX_USER_MONTHLY_RUN_LIMIT"), 30, minimum=1, maximum=1000
        ),
        max_concurrent_sandboxes=_parse_int(
            os.getenv("SANDBOX_MAX_CONCURRENT"),
            2,
            minimum=1,
            maximum=2 if free_tier_mode else 10,
        ),
        max_session_timeout_seconds=_parse_int(
            os.getenv("SANDBOX_SESSION_TIMEOUT_SECONDS"),
            1800,
            minimum=60,
            maximum=1800 if free_tier_mode else 2700,
        ),
        poll_interval_seconds=_parse_timeout(os.getenv("SANDBOX_POLL_INTERVAL_SECONDS"), 1.5),
        max_poll_seconds=_parse_timeout(os.getenv("SANDBOX_MAX_POLL_SECONDS"), 60.0),
        install_timeout_seconds=_parse_int(
            os.getenv("SANDBOX_INSTALL_TIMEOUT_SECONDS"), 300, minimum=30, maximum=900
        ),
        free_tier_mode=free_tier_mode,
    )


def load_rate_limit_settings() -> RateLimitSettings:
    return RateLimitSettings(
        enabled=_parse_bool(os.getenv("RATE_LIMIT_ENABLED"), True),
        read_per_minute=_parse_int(
            os.getenv("RATE_LIMIT_READ_PER_MIN"), 180, minimum=10, maximum=10000
        ),
        write_per_minute=_parse_int(
            os.getenv("RATE_LIMIT_WRITE_PER_MIN"), 60, minimum=5, maximum=5000
        ),
        heavy_per_minute=_parse_int(
            os.getenv("RATE_LIMIT_HEAVY_PER_MIN"), 20, minimum=2, maximum=1000
        ),
        trusted_proxy_hops=_parse_int(
            os.getenv("RATE_LIMIT_TRUSTED_PROXY_HOPS"), 0, minimum=0, maximum=5
        ),
        max_tracked_clients=_parse_int(
            os.getenv("RATE_LIMIT_MAX_TRACKED_CLIENTS"), 50_000, minimum=1_000, maximum=1_000_000
        ),
        require_redis=_parse_bool(os.getenv("RATE_LIMIT_REQUIRE_REDIS"), False),
    )


def load_settings() -> Settings:
    """Load runtime configuration without exposing secrets."""
    raw_origins = os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGINS)
    cors_origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]

    github_api_url = os.getenv("GITHUB_API_URL", DEFAULT_GITHUB_API_URL).strip().rstrip("/")
    if not github_api_url:
        github_api_url = DEFAULT_GITHUB_API_URL

    raw_token = os.getenv("GITHUB_TOKEN", "").strip()
    github_token = raw_token or None

    timeout = _parse_timeout(
        os.getenv("GITHUB_TIMEOUT_SECONDS"),
        DEFAULT_GITHUB_TIMEOUT_SECONDS,
    )

    raw_database_url = os.getenv("DATABASE_URL", "").strip()

    return Settings(
        cors_origins=cors_origins,
        github_api_url=github_api_url,
        github_token=github_token,
        github_timeout_seconds=timeout,
        database_url=raw_database_url or None,
        redis_url=_optional("REDIS_URL"),
        auth=load_auth_settings(),
        model=load_model_settings(),
        execution_mode=load_execution_mode(),
        sandbox=load_sandbox_settings(),
        rate_limit=load_rate_limit_settings(),
        free_tier_mode=_parse_bool(os.getenv("FREE_TIER_MODE"), True),
        worker_trigger_token=_optional("WORKER_TRIGGER_TOKEN"),
    )
