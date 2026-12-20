import asyncio

import httpx
import pytest

from app.model_router import (
    ModelRouteExhausted,
    ModelTarget,
    describe_model_failure,
    generate_with_fallback,
    is_retryable_provider_error,
    load_agent_model_targets,
    prioritize_agent_model_targets,
    rank_free_model_catalog,
)
from app.provider_adapters import (
    ProviderConnectionError,
    ProviderHTTPError,
    ProviderInvalidResponseError,
)


class StubProvider:
    def __init__(self, name, result=None, error=None):
        self.name = name
        self.result = result or {"ok": True}
        self.error = error
        self.calls = 0

    async def generate_plan_json(self, *, system_prompt, user_payload):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def test_primary_success_does_not_call_fallback():
    primary = StubProvider("primary")
    fallback = StubProvider("fallback")
    result = asyncio.run(
        generate_with_fallback(
            primary=ModelTarget("openrouter", "model-a", primary),
            fallbacks=[ModelTarget("ollama", "model-b", fallback)],
            system_prompt="system",
            user_payload={},
        )
    )
    assert result.provider == "openrouter"
    assert result.fallback_used is False
    assert fallback.calls == 0


def test_transient_primary_failure_uses_fallback():
    primary = StubProvider("primary", error=httpx.ConnectError("offline"))
    fallback = StubProvider("fallback")
    result = asyncio.run(
        generate_with_fallback(
            primary=ModelTarget("openrouter", "model-a", primary),
            fallbacks=[ModelTarget("ollama", "model-b", fallback)],
            system_prompt="system",
            user_payload={},
            # Coding execution must move to the fallback instead of spending its
            # shared wall-clock budget retrying the same stalled primary.
            max_attempts=1,
        )
    )
    assert result.provider == "ollama"
    assert result.fallback_used is True
    assert primary.calls == 1
    assert fallback.calls == 1


def test_primary_timeout_uses_fallback_without_repeating_primary():
    primary = StubProvider("primary", error=ProviderConnectionError("openrouter", timed_out=True))
    fallback = StubProvider("fallback")
    result = asyncio.run(
        generate_with_fallback(
            primary=ModelTarget("openrouter", "model-a", primary),
            fallbacks=[ModelTarget("ollama", "model-b", fallback)],
            system_prompt="system",
            user_payload={},
            max_attempts=1,
        )
    )

    assert result.provider == "ollama"
    assert result.fallback_used is True
    assert primary.calls == 1
    assert fallback.calls == 1


def test_auth_failure_does_not_fallback():
    request = httpx.Request("POST", "https://provider.test")
    response = httpx.Response(401, request=request)
    primary = StubProvider(
        "primary", error=httpx.HTTPStatusError("unauthorized", request=request, response=response)
    )
    fallback = StubProvider("fallback")
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(
            generate_with_fallback(
                primary=ModelTarget("openrouter", "model-a", primary),
                fallbacks=[ModelTarget("ollama", "model-b", fallback)],
                system_prompt="system",
                user_payload={},
            )
        )
    assert fallback.calls == 0


def test_exhausted_retryable_targets_raise_safe_error():
    primary = StubProvider("primary", error=httpx.ConnectError("offline"))
    fallback = StubProvider("fallback", error=httpx.ConnectError("offline"))
    with pytest.raises(ModelRouteExhausted):
        asyncio.run(
            generate_with_fallback(
                primary=ModelTarget("openrouter", "model-a", primary),
                fallbacks=[ModelTarget("ollama", "model-b", fallback)],
                system_prompt="system",
                user_payload={},
                max_attempts=2,
            )
        )
    assert primary.calls == 2
    assert fallback.calls == 2


def test_coding_route_tries_each_configured_target_once_before_exhaustion():
    primary = StubProvider("primary", error=httpx.ConnectError("offline"))
    fallback_one = StubProvider("fallback-one", error=httpx.ConnectError("offline"))
    fallback_two = StubProvider("fallback-two", error=httpx.ConnectError("offline"))

    with pytest.raises(ModelRouteExhausted) as caught:
        asyncio.run(
            generate_with_fallback(
                primary=ModelTarget("openrouter", "model-a", primary),
                fallbacks=[
                    ModelTarget("groq", "model-b", fallback_one),
                    ModelTarget("ollama", "model-c", fallback_two),
                ],
                system_prompt="system",
                user_payload={},
                max_attempts=1,
            )
        )

    assert [primary.calls, fallback_one.calls, fallback_two.calls] == [1, 1, 1]
    assert caught.value.attempts == 3
    assert len(caught.value.failures) == 3


def test_total_router_timeout_is_bounded():
    async def slow():
        await asyncio.sleep(0.05)

    class SlowProvider:
        name = "slow"

        async def generate_plan_json(self, *, system_prompt, user_payload):
            await slow()
            return {"ok": True}

    with pytest.raises(ModelRouteExhausted, match="time limit"):
        asyncio.run(
            generate_with_fallback(
                primary=ModelTarget("openrouter", "slow-model", SlowProvider()),
                fallbacks=[],
                system_prompt="system",
                user_payload={},
                max_total_seconds=0.001,
            )
        )


def test_invalid_structured_output_uses_configured_free_fallback():
    primary = StubProvider("primary", error=ProviderInvalidResponseError("invalid JSON"))
    free_fallback = StubProvider("openrouter-free")
    result = asyncio.run(
        generate_with_fallback(
            primary=ModelTarget("openrouter", "paid-model", primary),
            fallbacks=[ModelTarget("openrouter", "openrouter/free", free_fallback)],
            system_prompt="system",
            user_payload={},
        )
    )

    assert result.model == "openrouter/free"
    assert result.fallback_used is True
    assert free_fallback.calls == 1


def test_agent_fallback_order_keeps_same_provider_free_router():
    primary = ModelTarget("openrouter", "selected-model", StubProvider("primary"))
    free_fallback = ModelTarget("openrouter", "openrouter/free", StubProvider("free"))
    secondary = ModelTarget("groq", "backup-model", StubProvider("secondary"))

    ordered = prioritize_agent_model_targets(
        [primary, free_fallback, secondary],
        primary_provider="openrouter",
        fallback_enabled=True,
    )

    assert ordered == [primary, free_fallback, secondary]
    assert prioritize_agent_model_targets(
        [primary, free_fallback, secondary],
        primary_provider="openrouter",
        fallback_enabled=False,
    ) == [primary]


def test_free_openrouter_primary_gets_only_zero_cost_router_fallback_when_disabled():
    primary = ModelTarget(
        "openrouter",
        "~recursive/flint-latest:free",
        StubProvider("primary", error=ProviderConnectionError("openrouter", timed_out=True)),
    )
    free_router = ModelTarget("openrouter", "openrouter/free", StubProvider("free-router"))
    other_paid_provider = ModelTarget("groq", "paid-backup", StubProvider("paid-backup"))

    ordered = prioritize_agent_model_targets(
        [primary, free_router, other_paid_provider],
        primary_provider="openrouter",
        primary_model="~recursive/flint-latest:free",
        fallback_enabled=False,
    )
    assert ordered == [primary, free_router]

    result = asyncio.run(
        generate_with_fallback(
            primary=ordered[0],
            fallbacks=ordered[1:],
            system_prompt="system",
            user_payload={},
            max_attempts=1,
        )
    )
    assert result.model == "openrouter/free"
    assert result.fallback_used is True
    assert primary.adapter.calls == 1
    assert free_router.adapter.calls == 1
    assert other_paid_provider.adapter.calls == 0


def test_disabled_paid_openrouter_profile_does_not_get_automatic_fallback():
    primary = ModelTarget("openrouter", "provider/paid-model", StubProvider("primary"))
    free_router = ModelTarget("openrouter", "openrouter/free", StubProvider("free-router"))
    assert prioritize_agent_model_targets(
        [primary, free_router],
        primary_provider="openrouter",
        primary_model="provider/paid-model",
        fallback_enabled=False,
    ) == [primary]


def test_agent_fallback_order_matches_selected_provider_and_model():
    other_model = ModelTarget("openrouter", "other-model", StubProvider("other"))
    selected = ModelTarget("openrouter", "selected-model", StubProvider("selected"))
    backup = ModelTarget("groq", "backup-model", StubProvider("backup"))

    assert prioritize_agent_model_targets(
        [other_model, selected, backup],
        primary_provider="openrouter",
        primary_model="selected-model",
        fallback_enabled=True,
    ) == [selected, other_model, backup]


def test_profile_free_builtin_route_uses_only_validated_free_openrouter_model(
    session_factory,
) -> None:
    from app.ai_provider_store import UserAIProvider
    from app.model_router import load_agent_model_targets
    from app.models import User

    class Cipher:
        def decrypt(self, _value):
            return "decrypted-openrouter-key"

    with session_factory() as session:
        user = User(
            github_user_id=993301,
            github_login="free-openrouter-route",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        session.add(
            UserAIProvider(
                user_id=user.id,
                provider="openrouter",
                encrypted_api_key="encrypted-key",
                selected_model="~recursive/flint-latest:free",
                enabled=True,
                last_validation_status="valid",
            )
        )
        session.commit()
        targets = asyncio.run(
            load_agent_model_targets(
                session,
                user_id=user.id,
                cipher=Cipher(),
                agent_role="coding",
                primary_provider=None,
                primary_model=None,
                fallback_enabled=False,
                timeout_seconds=25,
            )
        )

    assert [(target.provider, target.model) for target in targets] == [
        ("openrouter", "~recursive/flint-latest:free"),
        ("openrouter", "openrouter/free"),
    ]


def test_profile_free_builtin_route_never_selects_paid_openrouter_model(
    session_factory,
) -> None:
    from app.ai_provider_store import UserAIProvider
    from app.model_router import load_agent_model_targets
    from app.models import User

    class Cipher:
        def decrypt(self, _value):
            return "decrypted-openrouter-key"

    with session_factory() as session:
        user = User(
            github_user_id=993302,
            github_login="paid-openrouter-route",
            access_status="approved",
        )
        session.add(user)
        session.flush()
        session.add(
            UserAIProvider(
                user_id=user.id,
                provider="openrouter",
                encrypted_api_key="encrypted-key",
                selected_model="provider/paid-coder",
                enabled=True,
                last_validation_status="valid",
            )
        )
        session.commit()
        targets = asyncio.run(
            load_agent_model_targets(
                session,
                user_id=user.id,
                cipher=Cipher(),
                agent_role="coding",
                primary_provider=None,
                primary_model=None,
                fallback_enabled=False,
                timeout_seconds=25,
            )
        )

    assert targets == []


def test_disabled_fallback_does_not_load_or_append_free_gateway_models(monkeypatch):
    from types import SimpleNamespace

    from app import model_router

    primary = ModelTarget("openrouter", "selected-model", StubProvider("primary"))
    gateway = SimpleNamespace(
        encrypted_api_key="encrypted-key",
        base_url="https://gateway.test/v1",
    )

    class Session:
        def scalar(self, _statement):
            return gateway

        def scalars(self, _statement):
            return SimpleNamespace(all=list)

    class Cipher:
        def decrypt(self, _value):
            return "decrypted-key"

    monkeypatch.setattr(model_router, "load_user_model_targets", lambda *args, **kwargs: [primary])
    monkeypatch.setattr(
        model_router,
        "validate_public_https_base_url",
        lambda *args, **kwargs: "https://gateway.test/v1",
    )

    async def unexpected_catalog_call(*args, **kwargs):
        raise AssertionError("Fallback-disabled profiles must not load fallback catalogs.")

    monkeypatch.setattr(model_router, "fetch_model_catalog", unexpected_catalog_call)

    targets = asyncio.run(
        load_agent_model_targets(
            Session(),
            user_id="user-1",
            cipher=Cipher(),
            agent_role="coding",
            primary_provider="openrouter",
            primary_model="selected-model",
            fallback_enabled=False,
        )
    )

    assert targets == [primary]


def test_openrouter_billing_failure_uses_zero_cost_fallback():
    primary = StubProvider("primary", error=ProviderHTTPError("openrouter", 402))
    free_fallback = StubProvider("openrouter-free")
    result = asyncio.run(
        generate_with_fallback(
            primary=ModelTarget("openrouter", "paid-model", primary),
            fallbacks=[ModelTarget("openrouter", "openrouter/free", free_fallback)],
            system_prompt="system",
            user_payload={},
        )
    )

    assert result.model == "openrouter/free"
    assert result.fallback_used is True


def test_fallback_provider_totals_usage_across_calls(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import asyncio
    from types import SimpleNamespace

    from app import model_router

    adapter = SimpleNamespace(last_usage={"total_tokens": 100, "cost_usd": 0.25})
    target = SimpleNamespace(provider="openrouter", model="m", adapter=adapter)

    async def fake_generate(**_kwargs):  # type: ignore[no-untyped-def]
        return SimpleNamespace(provider="openrouter", model="m", latency_ms=700, output={})

    monkeypatch.setattr(model_router, "generate_with_fallback", fake_generate)
    provider = model_router.FallbackModelProvider([target])  # type: ignore[list-item]
    for _ in range(2):
        asyncio.run(provider.generate_plan_json(system_prompt="", user_payload={}))

    assert provider.last_usage["total_tokens"] == 100
    assert provider.total_tokens == 200
    assert provider.total_cost_usd == 0.5
    assert provider.total_latency_ms == 1400


def test_total_timeout_keeps_earlier_failures_and_names_the_running_target():
    class Stalled:
        name = "stalled"

        async def generate_plan_json(self, *, system_prompt, user_payload):
            await asyncio.sleep(30)

    primary = StubProvider("primary", error=ProviderInvalidResponseError("bad JSON"))
    with pytest.raises(ModelRouteExhausted) as caught:
        asyncio.run(
            generate_with_fallback(
                primary=ModelTarget("openrouter", "paid-model", primary),
                fallbacks=[ModelTarget("ollama", "local-model", Stalled())],
                system_prompt="system",
                user_payload={},
                max_total_seconds=0.05,
            )
        )
    assert describe_model_failure(caught.value) == (
        "openrouter (paid-model): bad JSON; "
        "ollama (local-model): did not finish within the time limit"
    )


def test_coding_model_target_limit_matches_the_actual_profile_free_route():
    import uuid

    from app.agent_profile_store import UserAgentProfile
    from app.routes.tasks import _coding_model_target_limit

    assert _coding_model_target_limit(agent_profile=None, free_gateway_available=True) == 3
    assert (
        _coding_model_target_limit(
            agent_profile=None,
            free_gateway_available=False,
            profile_free_model="~recursive/flint-latest:free",
        )
        == 2
    )
    assert (
        _coding_model_target_limit(
            agent_profile=None,
            free_gateway_available=False,
            profile_free_model="openrouter/free",
        )
        == 1
    )
    assert (
        _coding_model_target_limit(
            agent_profile=UserAgentProfile(
                user_id=uuid.uuid4(),
                role="coding",
                provider="openrouter",
                model="~recursive/flint-latest:free",
                fallback_enabled=False,
            ),
            free_gateway_available=False,
        )
        == 2
    )
    assert (
        _coding_model_target_limit(
            agent_profile=UserAgentProfile(
                user_id=uuid.uuid4(),
                role="coding",
                provider="openrouter",
                model="paid/model",
                fallback_enabled=False,
            ),
            free_gateway_available=False,
        )
        == 1
    )


def test_coding_model_time_budget_only_splits_across_enabled_candidates():
    from app.routes.tasks import _model_time_limits

    total_one, per_target_one = _model_time_limits(
        600, 190, max_targets=1, max_total_seconds=180
    )
    total_two, per_target_two = _model_time_limits(
        600, 190, max_targets=2, max_total_seconds=180
    )
    total_three, per_target_three = _model_time_limits(
        600, 190, max_targets=3, max_total_seconds=180
    )
    custom_total, custom_per_target = _model_time_limits(600, 180, max_targets=1)

    assert total_one == total_two == total_three == 180
    assert per_target_one == 180
    assert per_target_two == 90
    assert per_target_three == 60
    # Standard/custom-profile routes keep the historical 90-second cap.
    assert custom_total == custom_per_target == 90


def test_coding_model_time_budget_rejects_invalid_total_limit():
    from app.routes.tasks import _model_time_limits

    with pytest.raises(ValueError, match="max_total_seconds"):
        _model_time_limits(600, 180, max_total_seconds=0)


def test_coding_model_time_budget_rejects_invalid_candidate_count():
    from app.routes.tasks import _model_time_limits
    from app.routes.tasks import _model_time_limits

    with pytest.raises(ValueError, match="max_targets must be 1, 2 or 3"):
        _model_time_limits(600, 180, max_targets=4)


def test_missing_primary_stays_empty_for_configured_provider_policy():
    backup = ModelTarget("openrouter", "backup", StubProvider("backup"))
    assert (
        prioritize_agent_model_targets(
            [backup], primary_provider="freellmapi", fallback_enabled=True
        )
        == []
    )
    assert (
        prioritize_agent_model_targets(
            [backup], primary_provider="freellmapi", fallback_enabled=False
        )
        == []
    )


def test_free_model_catalog_is_ranked_by_agent_success_then_latency():
    from types import SimpleNamespace

    catalog = [
        {"id": "slow", "free": True},
        {"id": "reliable", "free": True},
        {"id": "unknown", "free": True},
        {"id": "paid", "free": False},
        {"id": "unknown-price", "free": None},
    ]
    events = [
        SimpleNamespace(
            provider="freellmapi:slow",
            requested_model="slow",
            served_model="slow",
            status="completed",
            latency_ms=9000,
        ),
        SimpleNamespace(
            provider="freellmapi:slow",
            requested_model="slow",
            served_model="slow",
            status="failed",
            latency_ms=11000,
        ),
        SimpleNamespace(
            provider="freellmapi:reliable",
            requested_model="reliable",
            served_model="reliable",
            status="completed",
            latency_ms=700,
        ),
        SimpleNamespace(
            provider="freellmapi:reliable",
            requested_model="reliable",
            served_model="reliable",
            status="completed",
            latency_ms=800,
        ),
    ]
    ranked = rank_free_model_catalog(catalog, events)
    assert [item["id"] for item in ranked] == ["reliable", "unknown", "slow"]
    assert all(item["free"] is True for item in ranked)


def test_fallback_provider_preserves_timeout_telemetry_on_exhaustion(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app import model_router

    timeout = TimeoutError()
    failure = model_router.ModelRouteExhausted(
        "configured routes timed out",
        [("openrouter", "slow-free-model", timeout)],
        latency_ms=12_500,
        attempts=2,
    )

    async def fail(**_kwargs):  # type: ignore[no-untyped-def]
        raise failure

    monkeypatch.setattr(model_router, "generate_with_fallback", fail)
    provider = model_router.FallbackModelProvider(
        [ModelTarget("openrouter", "slow-free-model", StubProvider("primary"))]
    )

    with pytest.raises(model_router.ModelRouteExhausted):
        asyncio.run(provider.generate_plan_json(system_prompt="", user_payload={}))

    assert provider.last_failures == failure.failures
    assert provider.total_latency_ms == 12_500
    assert provider.total_attempts == 2


def test_model_not_found_can_fall_back_but_auth_errors_cannot():
    assert is_retryable_provider_error(ProviderHTTPError("freellmapi", 404))
    assert not is_retryable_provider_error(ProviderHTTPError("freellmapi", 401))
