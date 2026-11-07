"""The network gateway (ARCHITECTURE § 6, ADR-0006, ADR-0011). T3.1: the decision core. T3.2: the
CONNECT proxy on a Unix socket (``server.Gateway``)."""

from projectfence.gateway.decide import (
    BUILT_IN,
    PORT,
    Allowlist,
    Decision,
    Reason,
    decide,
    public,
    system_resolver,
)

__all__ = [
    "BUILT_IN",
    "PORT",
    "Allowlist",
    "Decision",
    "Reason",
    "decide",
    "public",
    "system_resolver",
]
