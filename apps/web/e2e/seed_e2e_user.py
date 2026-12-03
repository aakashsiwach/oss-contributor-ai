"""Seed the authenticated E2E user with a validated provider and tested agent profile.

The browser E2E suite focuses on the contribution lifecycle. Provider validation and agent
test-run behavior are covered by API tests; this fixture makes the setup state explicit and
deterministic without calling external model-provider APIs.
"""

from datetime import UTC, datetime

from app.agent_profile_store import UserAgentProfile, UserAgentRun
from app.ai_provider_store import UserAIProvider
from app.config import load_settings
from app.crypto import TokenCipher
from app.db import create_db_engine, create_session_factory
from app.models import User


def main() -> None:
    settings = load_settings()
    cipher = TokenCipher(settings.auth.token_encryption_keys)
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    now = datetime.now(UTC)
    try:
        with session_factory() as session:
            user = User(
                github_user_id=9001,
                github_login="e2e-user",
                access_status="approved",
            )
            session.add(user)
            session.flush()

            provider = UserAIProvider(
                user_id=user.id,
                provider="openrouter",
                encrypted_api_key=cipher.encrypt("e2e-openrouter-key"),
                selected_model="e2e/mock-model",
                priority=1,
                enabled=True,
                key_hint="test",
                last_validated_at=now,
                last_validation_status="valid",
            )
            session.add(provider)
            session.flush()

            profile = UserAgentProfile(
                user_id=user.id,
                role="research",
                enabled=True,
                provider="openrouter",
                model="e2e/mock-model",
                instructions="Use only the supplied E2E fixtures.",
                allowed_tools=["github.read"],
                context_budget=16000,
                max_output_tokens=2048,
                max_wall_seconds=60,
                max_cost_usd=1.0,
                fallback_enabled=False,
            )
            session.add(profile)
            session.flush()

            session.add(
                UserAgentRun(
                    user_id=user.id,
                    profile_id=profile.id,
                    role="research",
                    status="completed",
                    provider="openrouter",
                    model="e2e/mock-model",
                    latency_ms=10,
                    prompt_tokens=20,
                    completion_tokens=10,
                    total_tokens=30,
                    cost_usd=0.001,
                    created_at=now,
                    completed_at=now,
                )
            )
            session.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
