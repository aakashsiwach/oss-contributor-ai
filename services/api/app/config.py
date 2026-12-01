import os
from dataclasses import dataclass

DEFAULT_CORS_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"
DEFAULT_GITHUB_API_URL = "https://api.github.com"
DEFAULT_GITHUB_TIMEOUT_SECONDS = 15.0


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    cors_origins: list[str]
    github_api_url: str
    github_token: str | None
    github_timeout_seconds: float
    database_url: str | None = None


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
    )
