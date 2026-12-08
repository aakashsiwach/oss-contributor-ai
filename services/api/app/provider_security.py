"""Outbound endpoint validation for user-configured model gateways and Ollama instances.

Application checks reject non-public DNS answers and are repeated before each call.
A production egress firewall/proxy is still required to prevent DNS TOCTOU attacks.
"""

import ipaddress
import socket
from urllib.parse import urlparse


def _resolve_hostname(host: str, port: int) -> list[tuple]:
    """Resolve a provider hostname without exposing global DNS mocking to callers."""
    return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)


class UnsafeProviderEndpoint(ValueError):
    """Raised when a user-supplied inference endpoint is not safe to contact."""


def validate_public_https_base_url(
    raw: str | None,
    *,
    provider_label: str,
    required_path_suffix: str | None = None,
) -> str:
    """Validate a user-owned HTTPS endpoint before every outbound request.

    DNS checks reject private, loopback, link-local and reserved destinations. They
    reduce SSRF risk but cannot close DNS time-of-check/time-of-use races by themselves;
    production deployments must also enforce outbound egress policy.
    """
    if not raw:
        raise UnsafeProviderEndpoint(f"{provider_label} requires a reachable base_url.")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise UnsafeProviderEndpoint(f"{provider_label} connections must use HTTPS.")
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise UnsafeProviderEndpoint(f"{provider_label} URL is invalid.")
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise UnsafeProviderEndpoint(f"{provider_label} URL port is invalid.") from exc
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address is not None:
        if not address.is_global:
            raise UnsafeProviderEndpoint(
                f"{provider_label} URL resolves to a prohibited IP address."
            )
    else:
        try:
            resolved = _resolve_hostname(parsed.hostname, port)
        except OSError as exc:
            raise UnsafeProviderEndpoint(
                f"{provider_label} hostname could not be safely resolved."
            ) from exc
        if not resolved:
            raise UnsafeProviderEndpoint(f"{provider_label} hostname could not be safely resolved.")
        for item in resolved:
            try:
                resolved_address = ipaddress.ip_address(item[4][0])
            except ValueError as exc:
                raise UnsafeProviderEndpoint(
                    f"{provider_label} hostname returned an invalid address."
                ) from exc
            if not resolved_address.is_global:
                raise UnsafeProviderEndpoint(
                    f"{provider_label} hostname resolves to a prohibited IP address."
                )
    normalized_path = parsed.path.rstrip("/")
    if required_path_suffix and not normalized_path.endswith(required_path_suffix):
        raise UnsafeProviderEndpoint(
            f"{provider_label} base_url must end with {required_path_suffix}."
        )
    return raw.rstrip("/")


def validate_ollama_base_url(raw: str | None) -> str:
    """Backward-compatible public HTTPS validation for Ollama endpoints."""
    return validate_public_https_base_url(raw, provider_label="Ollama")
