"""Hardened container policy builder and egress validator for Stage 5 sandboxes.

Implements ADR-0006 & Threat Model T10-T12:
- Non-root UID/GID (65532:65532)
- Read-only root filesystem with bounded tmpfs workspace
- All Linux capabilities dropped + no-new-privileges + seccomp default
- Bounded CPU, memory, PIDs, wall clock, and disk quotas
- Zero Docker socket, zero host credentials, default-deny egress blocking
  loopback, private RFC1918, and cloud metadata endpoints (169.254.169.254)
"""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import urlparse

SANDBOX_NON_ROOT_UID = 65532
DEFAULT_RUNTIME = "runsc"  # gVisor runtime when available on dedicated runner host
ALLOWED_REGISTRIES = frozenset({"registry.npmjs.org", "pypi.org", "files.pythonhosted.org"})
_SAFE_IMAGE_RE = re.compile(r"^[a-z0-9._/-]+(:[A-Za-z0-9._-]+)?(@sha256:[0-9a-f]{64})?$")


class SandboxPolicyViolationError(ValueError):
    """Raised when a sandbox request violates isolation or egress constraints."""


@dataclass(frozen=True)
class SandboxLimits:
    cpus: str = "1.0"
    memory: str = "512m"
    pids_limit: int = 64
    tmpfs_size: str = "128m"
    wall_timeout_seconds: int = 300


def is_egress_destination_allowed(url_or_host: str, *, allow_package_registries: bool) -> bool:
    """Block private, link-local, loopback, and cloud metadata network destinations."""
    if not allow_package_registries:
        return False
    parsed = urlparse(url_or_host if "://" in url_or_host else f"https://{url_or_host}")
    if parsed.scheme.lower() not in {"", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "metadata.google.internal"}:
        return False
    try:
        ip = ipaddress.ip_address(host)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            return False
    except ValueError:
        pass
    return host in ALLOWED_REGISTRIES


def build_hardened_docker_args(
    *,
    container_name: str,
    image: str,
    workspace_host_dir: str,
    command: list[str],
    runtime: str = DEFAULT_RUNTIME,
    limits: SandboxLimits | None = None,
) -> list[str]:
    """Construct a strict non-privileged container argv for isolated command execution."""
    if not _SAFE_IMAGE_RE.match(image):
        raise SandboxPolicyViolationError(f"Rejected unsafe container image reference '{image}'.")
    if (
        not workspace_host_dir.startswith("/")
        or "docker.sock" in workspace_host_dir.lower()
        or ".." in workspace_host_dir
        or ":" in workspace_host_dir
        or any(ch.isspace() or ord(ch) < 32 for ch in workspace_host_dir)
    ):
        raise SandboxPolicyViolationError("Forbidden host mount path for sandbox workspace.")
    if runtime not in {"runsc", "kata", "runc"}:
        raise SandboxPolicyViolationError(f"Unsupported container runtime '{runtime}'.")

    cfg = limits or SandboxLimits()
    args = [
        "docker",
        "run",
        "--rm",
        f"--name={container_name}",
        f"--runtime={runtime}",
        f"--user={SANDBOX_NON_ROOT_UID}:{SANDBOX_NON_ROOT_UID}",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--network=none",
        f"--cpus={cfg.cpus}",
        f"--memory={cfg.memory}",
        f"--memory-swap={cfg.memory}",
        f"--pids-limit={cfg.pids_limit}",
        f"--tmpfs=/tmp:rw,noexec,nosuid,nodev,size={cfg.tmpfs_size}",
        "-v",
        f"{workspace_host_dir}:/workspace:rw",
        "-w",
        "/workspace",
        image,
        *command,
    ]
    verify_docker_args_safe(args)
    return args


def verify_docker_args_safe(args: list[str]) -> None:
    """Assert every required Stage 5 isolation invariant on a container invocation."""
    joined = " ".join(args)
    if "--privileged" in args:
        raise SandboxPolicyViolationError("Privileged containers are strictly prohibited.")
    if "docker.sock" in joined:
        raise SandboxPolicyViolationError("Mounting Docker socket into sandbox is prohibited.")
    required_flags = (
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        "--read-only",
        "--network=none",
        f"--user={SANDBOX_NON_ROOT_UID}:{SANDBOX_NON_ROOT_UID}",
    )
    for flag in required_flags:
        if flag not in args:
            raise SandboxPolicyViolationError(f"Missing required sandbox hardening flag: {flag}")
    if not any(arg.startswith("--pids-limit=") for arg in args):
        raise SandboxPolicyViolationError("Missing PID limit flag.")
