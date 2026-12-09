"""Strict verification for the repository's GitHub Actions worker identity.

The worker endpoint accepts OIDC tokens only from this repository's trusted
workflow on main. No token is logged or persisted; tokens are short-lived.
"""

import base64
import json
import time
from collections.abc import Mapping
from typing import Any

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

GITHUB_ACTIONS_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
GITHUB_ACTIONS_OIDC_JWKS_URL = (
    "https://token.actions.githubusercontent.com/.well-known/jwks"
)
GITHUB_ACTIONS_OIDC_AUDIENCE = "oss-contributor-ai-worker"
TRUSTED_REPOSITORY = "aakashsiwach/oss-contributor-ai"
TRUSTED_REPOSITORY_ID = "1479424293"
TRUSTED_REF = "refs/heads/main"
TRUSTED_WORKFLOW_REF = (
    "aakashsiwach/oss-contributor-ai/"
    ".github/workflows/autonomous-worker.yml@refs/heads/main"
)
TRUSTED_SUBJECT = (
    "repo:aakashsiwach/oss-contributor-ai:ref:refs/heads/main"
)
TRUSTED_EVENTS = frozenset({"push", "schedule", "workflow_dispatch"})


class GitHubActionsOIDCError(ValueError):
    """Raised when a scheduler token is not from the trusted GitHub workflow."""


def _decode_segment(value: str) -> bytes:
    if not value or len(value) > 16_384:
        raise ValueError("Invalid JWT segment.")
    return base64.b64decode(
        value + ("=" * (-len(value) % 4)),
        altchars=b"-_",
        validate=True,
    )


def _json_segment(value: str) -> dict[str, Any]:
    decoded = json.loads(_decode_segment(value))
    if not isinstance(decoded, dict):
        raise ValueError("JWT segment must contain a JSON object.")
    return decoded


def _public_key_from_jwk(jwk: Mapping[str, Any]) -> rsa.RSAPublicKey:
    if jwk.get("kty") != "RSA" or jwk.get("use") not in {None, "sig"}:
        raise ValueError("Unsupported signing key.")
    if jwk.get("alg") not in {None, "RS256"}:
        raise ValueError("Unsupported signing algorithm.")
    modulus = int.from_bytes(_decode_segment(str(jwk["n"])), "big")
    exponent = int.from_bytes(_decode_segment(str(jwk["e"])), "big")
    public_key = rsa.RSAPublicNumbers(exponent, modulus).public_key()
    if public_key.key_size < 2048:
        raise ValueError("Signing key is too small.")
    return public_key


def _validate_claims(claims: Mapping[str, Any], *, now: float) -> None:
    audience = claims.get("aud")
    audiences = {audience} if isinstance(audience, str) else set(audience or [])
    if GITHUB_ACTIONS_OIDC_AUDIENCE not in audiences:
        raise ValueError("Unexpected token audience.")

    expected = {
        "iss": GITHUB_ACTIONS_OIDC_ISSUER,
        "sub": TRUSTED_SUBJECT,
        "repository": TRUSTED_REPOSITORY,
        "repository_id": TRUSTED_REPOSITORY_ID,
        "ref": TRUSTED_REF,
        "workflow_ref": TRUSTED_WORKFLOW_REF,
    }
    for claim, expected_value in expected.items():
        if claims.get(claim) != expected_value:
            raise ValueError(f"Unexpected OIDC {claim} claim.")

    if claims.get("event_name") not in TRUSTED_EVENTS:
        raise ValueError("Unexpected GitHub Actions event.")

    issued_at = claims.get("iat")
    expires_at = claims.get("exp")
    not_before = claims.get("nbf", issued_at)
    if not isinstance(issued_at, (int, float)) or not isinstance(expires_at, (int, float)):
        raise ValueError("Missing OIDC token lifetime.")
    if not isinstance(not_before, (int, float)):
        raise ValueError("Invalid OIDC activation time.")
    if expires_at <= now or issued_at > now + 60 or issued_at < now - 600:
        raise ValueError("OIDC token is expired or outside its validity window.")
    if not_before > now + 60 or expires_at <= issued_at or expires_at - issued_at > 600:
        raise ValueError("OIDC token lifetime is invalid.")


async def verify_github_actions_oidc_token(
    token: str,
    *,
    http_client: httpx.AsyncClient,
) -> None:
    """Verify the GitHub signature and enforce the exact repository/workflow identity."""
    try:
        if not isinstance(token, str) or len(token) > 16_384:
            raise ValueError("Invalid token size.")
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Malformed JWT.")
        header = _json_segment(parts[0])
        claims = _json_segment(parts[1])
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise ValueError("Unsupported JWT header.")

        response = await http_client.get(GITHUB_ACTIONS_OIDC_JWKS_URL, timeout=10.0)
        response.raise_for_status()
        jwks_document = response.json()
        keys = jwks_document.get("keys") if isinstance(jwks_document, dict) else None
        if not isinstance(keys, list):
            raise ValueError("Invalid GitHub signing-key response.")
        signing_key = next(
            (
                key
                for key in keys
                if isinstance(key, dict)
                and key.get("kid") == header["kid"]
                and key.get("kty") == "RSA"
            ),
            None,
        )
        if signing_key is None:
            raise ValueError("GitHub signing key was not found.")

        public_key = _public_key_from_jwk(signing_key)
        signature = _decode_segment(parts[2])
        signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
        public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        _validate_claims(claims, now=time.time())
    except (
        httpx.HTTPError,
        InvalidSignature,
        KeyError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
    ) as exc:
        raise GitHubActionsOIDCError("GitHub Actions identity could not be verified.") from exc
