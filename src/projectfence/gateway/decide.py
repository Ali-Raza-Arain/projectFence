"""The gateway's decision core (ARCHITECTURE § 6; FR-NET-002 to 004, TH-10; T3.1).

``decide(host, port, allowlist, resolver)`` says whether the sandbox may connect, and to which
addresses. The host text comes from the agent: it is hostile input.

- **Port:** only 443 (owner decision 2026-12-07). Nothing leaves unencrypted.
- **Host name:** ASCII only (checked before lowercasing: the Kelvin sign lowercases to ``k``),
  lowercased, one trailing dot removed, then checked with the policy's domain rules
  (``policy.domains``). IP literals are refused, including bracketed IPv6 and numeric forms such
  as ``127.1`` or ``0x7f000001`` (the last label must start with a letter).
- **Allowlist:** the built-in names (exact) and the policy list: exact names, or ``*.domain``
  for any subdomain, never the bare domain.
- **Addresses:** the name is resolved once. Every address must be public (``public()``); if
  one is not, the name is refused. The decision carries every checked address, in resolver
  order, and the proxy connects only to those (owner decision 2026-12-07), so DNS cannot change
  the answer between the check and the connect.

``public()`` does not trust ``is_global`` alone. On Python 3.12 it is True for multicast, for
NAT64 (``64:ff9b::/96``) forms of private addresses, for IPv4-compatible ``::a.b.c.d`` and for
site-local ``fec0::/10``. Those are refused explicitly.
"""

import enum
import ipaddress
import socket
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from projectfence.policy import domains

BUILT_IN = ("api.anthropic.com", "platform.claude.com")  # FR-NET-002
PORT = 443

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address
type Resolver = Callable[[str], Sequence[str]]

_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")


class Reason(enum.Enum):
    """Why a connection is blocked."""

    PORT = "only port 443 is allowed"
    BAD_NAME = "not a valid host name"
    IP_LITERAL = "IP addresses are not allowed"
    NOT_LISTED = "not in the allowlist"
    UNRESOLVED = "the name does not resolve"
    NOT_PUBLIC = "the name resolves to a non-public address"


@dataclass(frozen=True)
class Decision:
    host: str  # the normalized name; empty when the text was not a valid name or was an IP
    port: int
    reason: Reason | None = None  # None means allowed
    addresses: tuple[Address, ...] = ()  # the checked addresses to connect to, in order

    @property
    def allowed(self) -> bool:
        return self.reason is None


class Allowlist:
    """The built-in names and the policy's ``network.allow`` (already normalized, T2.3)."""

    def __init__(self, policy_allow: Iterable[str] = ()) -> None:
        exact = set(BUILT_IN)
        suffixes = set()
        for entry in policy_allow:
            if entry.startswith("*."):
                suffixes.add(entry[1:])  # ".example.com": a subdomain, never the bare name
            else:
                exact.add(entry)
        self._exact = frozenset(exact)
        self._suffixes = tuple(sorted(suffixes))

    def allows(self, host: str) -> bool:
        return host in self._exact or host.endswith(self._suffixes)


def public(address: Address) -> bool:
    """True only for a globally routable unicast address (see the module docstring)."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return public(address.ipv4_mapped)
        if any(address in net for net in _NAT64):
            return public(ipaddress.IPv4Address(int(address) & 0xFFFFFFFF))
        if address in _IPV4_COMPATIBLE or address.is_site_local:
            return False
    # On Python 3.12, is_global is already False for private, loopback, link-local and reserved
    # addresses; those four are kept as a backup in case a later Python changes is_global (it
    # changed between 3.11 and 3.13). A test pins today's behaviour (M3 review, owner decision).
    return address.is_global and not (
        address.is_multicast
        or address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
        or address.is_reserved
    )


def system_resolver(host: str) -> list[str]:
    """The host's resolver (``getaddrinfo``). Raises ``OSError`` if the name does not resolve."""
    infos = socket.getaddrinfo(host, PORT, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _ip_literal(name: str) -> bool:
    if name.startswith("["):  # also caught below; kept as a plain, first rule (M3 review)
        return True
    try:
        ipaddress.ip_address(name)
    except ValueError:
        last = name.rsplit(".", 1)[-1]
        return bool(last) and not last[0].isalpha()  # 127.1, 0x7f000001, 2130706433
    return True


def _normal_name(text: str) -> tuple[str, Reason | None]:
    if not text.isascii():
        return "", Reason.BAD_NAME
    name = text.lower()
    name = name[:-1] if name.endswith(".") else name
    if _ip_literal(name):
        return "", Reason.IP_LITERAL
    # domains.problem() would strip a second trailing dot itself, so refuse one here.
    if "*" in name or name.endswith(".") or domains.problem(name) is not None:
        return "", Reason.BAD_NAME
    return name, None


def decide(host: str, port: int, allowlist: Allowlist, resolver: Resolver) -> Decision:
    """Decide one connection attempt. Never raises for bad input: it blocks."""
    name, reason = _normal_name(host)
    if reason is not None:
        return Decision(name, port, reason)
    if port != PORT:
        return Decision(name, port, Reason.PORT)
    if not allowlist.allows(name):
        return Decision(name, port, Reason.NOT_LISTED)
    try:
        texts = resolver(name)
    except OSError:
        return Decision(name, port, Reason.UNRESOLVED)
    addresses: list[Address] = []
    for text in texts:
        try:
            address = ipaddress.ip_address(text)
        except ValueError:
            return Decision(name, port, Reason.NOT_PUBLIC)
        if not public(address):
            return Decision(name, port, Reason.NOT_PUBLIC)
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        return Decision(name, port, Reason.UNRESOLVED)
    return Decision(name, port, None, tuple(addresses))
