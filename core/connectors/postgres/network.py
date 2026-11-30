"""Network safety for the Postgres connector (SPEC-005 R3).

The implementation moved to `core/common/netguard.py` (SPEC-010 R3) so the webhook notification
channel can reuse it; this module re-exports the same names so existing callers (the connector,
`apps/api/routes/connections.py`) are unaffected. Connects to the validated IP literal via libpq's
`hostaddr`, keeping the original `host` only for TLS verification (SNI / certificate hostname
check): a later re-resolution of `host` (DNS rebinding) cannot change which address the driver
talks to, since libpq never re-resolves `host` for the network connection when `hostaddr` is
present.
"""

from core.common.netguard import (
    HostNotAllowed,
    IPAddress,
    Resolver,
    allow_private_hosts,
    default_resolve,
    resolve_and_validate_host,
)

__all__ = [
    "IPAddress",
    "Resolver",
    "HostNotAllowed",
    "allow_private_hosts",
    "default_resolve",
    "resolve_and_validate_host",
]
