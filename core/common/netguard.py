"""Shared SSRF-protection network safety (originally SPEC-005 R3, generalized by SPEC-010 R3 to be
reusable by both the Postgres connector and the webhook notification channel).

Resolves a host and validates every address it resolves to *before* connecting: block link-local
and cloud-metadata ranges always, private/loopback/CGNAT ranges only in `APP_ENV=prod` (unless
`ALLOW_PRIVATE_HOSTS=true`), and return ONE validated IP literal so the caller can pin its
connection to that address (never re-resolving the hostname later, which would defeat the check
via DNS rebinding).
"""

import asyncio
import ipaddress
import socket
from collections.abc import Callable

from core.common.settings import get_settings

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

# R3: always blocked, in every environment.
_ALWAYS_BLOCKED_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("169.254.0.0/16"),  # link-local, incl. 169.254.169.254 cloud metadata
    ipaddress.ip_network("fe80::/10"),  # link-local IPv6
    ipaddress.ip_network("fd00:ec2::254/128"),  # AWS IMDSv6
)

# R3: blocked only in APP_ENV=prod, unless ALLOW_PRIVATE_HOSTS=true.
_PRIVATE_NETWORKS: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # carrier-grade NAT
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),  # unique local
)

Resolver = Callable[[str, int], list[str]]


class HostNotAllowed(ValueError):
    """Raised for a blocked host or address; maps to `422 policy_blocked` / `host_not_allowed`."""

    code = "host_not_allowed"


def _blocked_reason(addr: IPAddress, *, allow_private: bool) -> str | None:
    if addr.is_unspecified:
        return "the unspecified address"
    if addr.is_multicast:
        return "a multicast address"
    for network in _ALWAYS_BLOCKED_NETWORKS:
        if addr in network:
            return f"a link-local or cloud-metadata address ({network})"
    if not allow_private:
        for network in _PRIVATE_NETWORKS:
            if addr in network:
                return f"a private address ({network})"
    return None


def allow_private_hosts() -> bool:
    """True when private/loopback/CGNAT ranges are currently allowed (R3): always outside
    `APP_ENV=prod`, and in `prod` only when `ALLOW_PRIVATE_HOSTS=true`."""
    settings = get_settings()
    return settings.app_env != "prod" or settings.allow_private_hosts


def default_resolve(host: str, port: int) -> list[str]:
    """The real resolver: every distinct address `host` resolves to, in the order returned."""
    infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    seen: set[str] = set()
    ordered: list[str] = []
    for _family, _type, _proto, _canonname, sockaddr in infos:
        ip = str(sockaddr[0])
        if ip not in seen:
            seen.add(ip)
            ordered.append(ip)
    return ordered


async def resolve_and_validate_host(
    host: str, port: int, *, resolver: Resolver = default_resolve
) -> str:
    """Resolves `host`, validates every returned address against R3's rules, and returns ONE
    validated IP literal to use as a pinned connection address. Raises `HostNotAllowed` if
    resolution fails or any address is blocked (fail closed: one bad address rejects the whole
    host)."""
    allow_private = allow_private_hosts()

    try:
        addresses = await asyncio.to_thread(resolver, host, port)
    except socket.gaierror as exc:
        raise HostNotAllowed(f"could not resolve host {host!r}: {exc}") from exc

    if not addresses:
        raise HostNotAllowed(f"host {host!r} did not resolve to any address")

    validated: list[str] = []
    for ip_text in addresses:
        try:
            addr = ipaddress.ip_address(ip_text)
        except ValueError as exc:
            raise HostNotAllowed(f"{ip_text!r} is not a valid IP address") from exc
        reason = _blocked_reason(addr, allow_private=allow_private)
        if reason is not None:
            raise HostNotAllowed(f"address {ip_text} for host {host!r} is not allowed: {reason}")
        validated.append(ip_text)

    return validated[0]


__all__ = [
    "IPAddress",
    "Resolver",
    "HostNotAllowed",
    "allow_private_hosts",
    "default_resolve",
    "resolve_and_validate_host",
]
