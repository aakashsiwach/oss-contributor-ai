import base64
import json
import time

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.github_actions_oidc import (
    GITHUB_ACTIONS_OIDC_AUDIENCE,
    TRUSTED_REF,
    TRUSTED_REPOSITORY,
    TRUSTED_REPOSITORY_ID,
    TRUSTED_SUBJECT,
    TRUSTED_WORKFLOW_REF,
    GitHubActionsOIDCError,
    verify_github_actions_oidc_token,
)


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _token(private_key, *, overrides: dict | None = None) -> str:  # type: ignore[no-untyped-def]
    now = int(time.time())
    claims = {
        "iss": "https://token.actions.githubusercontent.com",
        "aud": GITHUB_ACTIONS_OIDC_AUDIENCE,
        "sub": TRUSTED_SUBJECT,
        "repository": TRUSTED_REPOSITORY,
        "repository_id": TRUSTED_REPOSITORY_ID,
        "ref": TRUSTED_REF,
        "workflow_ref": TRUSTED_WORKFLOW_REF,
        "event_name": "schedule",
        "iat": now,
        "nbf": now,
        "exp": now + 300,
    }
    claims.update(overrides or {})
    header = {"alg": "RS256", "kid": "test-key", "typ": "JWT"}
    header_part = _b64url(json.dumps(header, separators=(",", ":")).encode())
    claims_part = _b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header_part}.{claims_part}"
    signature = private_key.sign(
        signing_input.encode("ascii"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )
    return f"{signing_input}.{_b64url(signature)}"


def _jwks(private_key) -> dict:  # type: ignore[no-untyped-def]
    numbers = private_key.public_key().public_numbers()
    modulus = numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")
    exponent = numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, "big")
    return {
        "keys": [
            {
                "kid": "test-key",
                "kty": "RSA",
                "use": "sig",
                "alg": "RS256",
                "n": _b64url(modulus),
                "e": _b64url(exponent),
            }
        ]
    }


async def _verify(token: str, public_key_source: dict) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=public_key_source)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await verify_github_actions_oidc_token(token, http_client=client)


@pytest.fixture()
def signing_key():  # type: ignore[no-untyped-def]
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def test_trusted_subject_binds_immutable_owner_and_repository_ids() -> None:
    assert TRUSTED_SUBJECT == (
        "repo:aakashsiwach@55450641/oss-contributor-ai@1479424293:ref:refs/heads/main"
    )


@pytest.mark.asyncio
async def test_accepts_oidc_token_from_trusted_main_worker(
    signing_key,
) -> None:  # type: ignore[no-untyped-def]
    await _verify(_token(signing_key), _jwks(signing_key))


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("repository", "attacker/oss-contributor-ai"),
        ("repository_id", "1"),
        ("ref", "refs/heads/feature"),
        ("workflow_ref", "attacker/other/.github/workflows/worker.yml@refs/heads/main"),
        ("sub", "repo:aakashsiwach/oss-contributor-ai:pull_request"),
        ("event_name", "pull_request"),
        ("aud", "another-api"),
    ],
)
@pytest.mark.asyncio
async def test_rejects_tokens_outside_trusted_repository_and_workflow(
    signing_key, claim: str, value: str
) -> None:  # type: ignore[no-untyped-def]
    await_token = _token(signing_key, overrides={claim: value})
    with pytest.raises(GitHubActionsOIDCError):
        await _verify(await_token, _jwks(signing_key))


@pytest.mark.asyncio
async def test_rejects_expired_token(signing_key) -> None:  # type: ignore[no-untyped-def]
    expired = _token(signing_key, overrides={"iat": 1, "nbf": 1, "exp": 2})
    with pytest.raises(GitHubActionsOIDCError):
        await _verify(expired, _jwks(signing_key))


@pytest.mark.asyncio
async def test_rejects_token_signed_by_unknown_key(
    signing_key,
) -> None:  # type: ignore[no-untyped-def]
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = _token(signing_key)
    with pytest.raises(GitHubActionsOIDCError):
        await _verify(token, _jwks(other_key))


@pytest.mark.asyncio
async def test_rejects_malformed_token_without_fetching_keys() -> None:
    class NoNetworkClient:
        async def get(self, *_args, **_kwargs):
            raise AssertionError("Malformed JWT must be rejected before key lookup.")

    with pytest.raises(GitHubActionsOIDCError):
        await verify_github_actions_oidc_token("not-a-jwt", http_client=NoNetworkClient())  # type: ignore[arg-type]
