"""Outbound endpoint validation for user-configured Ollama instances.

Application checks reject non-public DNS answers and are repeated before each call.
A production egress firewall/proxy is still required to prevent DNS TOCTOU attacks.
"""
import ipaddress
import socket
from urllib.parse import urlparse


class UnsafeProviderEndpoint(ValueError):
    """Raised when a user-supplied inference endpoint is not safe to contact."""


def validate_ollama_base_url(raw: str | None) -> str:
    if not raw:
        raise UnsafeProviderEndpoint("Ollama requires a reachable base_url.")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise UnsafeProviderEndpoint("Cloud-hosted Ollama connections must use HTTPS.")
    if (
        not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise UnsafeProviderEndpoint("Ollama URL is invalid.")
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise UnsafeProviderEndpoint("Ollama URL port is invalid.") from exc
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        address = None
    if address is not None:
        if not address.is_global:
            raise UnsafeProviderEndpoint("Ollama URL resolves to a prohibited IP address.")
    else:
        try:
            resolved = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise UnsafeProviderEndpoint("Ollama hostname could not be safely resolved.") from exc
        if not resolved:
            raise UnsafeProviderEndpoint("Ollama hostname could not be safely resolved.")
        for item in resolved:
            try:
                resolved_address = ipaddress.ip_address(item[4][0])
            except ValueError as exc:
                raise UnsafeProviderEndpoint(
                    "Ollama hostname returned an invalid address."
                ) from exc
            if not resolved_address.is_global:
                raise UnsafeProviderEndpoint(
                    "Ollama hostname resolves to a prohibited IP address."
                )
    return raw.rstrip("/")
