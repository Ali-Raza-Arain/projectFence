"""T3.1: the gateway decision core (ARCHITECTURE § 6; FR-NET-002 to 004, TH-10)."""

import ipaddress
from collections.abc import Sequence

import pytest

from projectfence.gateway import Allowlist, Reason, decide, public

KELVIN = chr(0x212A)  # lowercases to an ASCII "k"

ALLOW = Allowlist(["pypi.org", "*.githubusercontent.com"])


class _Resolver:
    """A fake resolver: a fixed table; counts calls."""

    def __init__(self, table: dict[str, Sequence[str]] | None = None) -> None:
        self.table = table or {}
        self.calls: list[str] = []

    def __call__(self, host: str) -> Sequence[str]:
        self.calls.append(host)
        if host not in self.table:
            raise OSError("no such name")
        return self.table[host]


PUBLIC = {
    "api.anthropic.com": ["160.79.104.10"],
    "platform.claude.com": ["2607:6bc0::10"],
    "pypi.org": ["151.101.0.223", "2a04:4e42::223", "151.101.0.223"],
    "raw.githubusercontent.com": ["185.199.108.133"],
    "a.b.githubusercontent.com": ["185.199.108.133"],
}


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("api.anthropic.com", "api.anthropic.com"),
        ("platform.claude.com", "platform.claude.com"),
        ("API.Anthropic.COM", "api.anthropic.com"),
        ("api.anthropic.com.", "api.anthropic.com"),
        ("PyPI.org.", "pypi.org"),
        ("raw.githubusercontent.com", "raw.githubusercontent.com"),
        ("a.b.githubusercontent.com", "a.b.githubusercontent.com"),
    ],
)
def test_allowed_names_are_normalized(host: str, expected: str) -> None:
    # Covers: FR-NET-002, FR-NET-003
    decision = decide(host, 443, ALLOW, _Resolver(PUBLIC))
    assert decision.allowed
    assert decision.host == expected
    assert decision.addresses


def test_every_checked_address_is_returned_once_in_order() -> None:
    # Covers: FR-NET-003, TH-10
    resolver = _Resolver(PUBLIC)
    decision = decide("pypi.org", 443, ALLOW, resolver)
    assert decision.addresses == (
        ipaddress.ip_address("151.101.0.223"),
        ipaddress.ip_address("2a04:4e42::223"),
    )
    assert resolver.calls == ["pypi.org"]  # resolved once


@pytest.mark.parametrize(
    ("host", "reason"),
    [
        ("githubusercontent.com", Reason.NOT_LISTED),  # a *. rule never matches the bare domain
        ("evilgithubusercontent.com", Reason.NOT_LISTED),
        ("pypi.org.evil.example", Reason.NOT_LISTED),
        ("sub.pypi.org", Reason.NOT_LISTED),  # exact names allow no subdomains
        ("anthropic.com", Reason.NOT_LISTED),
        ("example.com", Reason.NOT_LISTED),
        ("api.anthropic.com..", Reason.BAD_NAME),
        ("", Reason.BAD_NAME),
        ("*.githubusercontent.com", Reason.BAD_NAME),
        ("pypi.org:443", Reason.BAD_NAME),
        ("pypi_org.com", Reason.BAD_NAME),
        (f"{KELVIN}.githubusercontent.com", Reason.BAD_NAME),
        ("api.anthropic.com\n", Reason.BAD_NAME),
    ],
)
def test_names_outside_the_list_or_invalid_are_blocked(host: str, reason: Reason) -> None:
    # Covers: FR-NET-004
    resolver = _Resolver(PUBLIC)
    decision = decide(host, 443, ALLOW, resolver)
    assert decision.reason is reason
    assert decision.addresses == ()
    assert resolver.calls == []


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "8.8.8.8",
        "127.1",
        "0x7f000001",
        "2130706433",
        "0177.0.0.1",
        "::1",
        "[::1]",
        "[2606:4700::1]",
        "2606:4700::1",
        "::ffff:127.0.0.1",
        "fe80::1%eth0",
    ],
)
def test_ip_literals_are_blocked(host: str) -> None:
    # Covers: FR-NET-004, TH-10
    resolver = _Resolver(PUBLIC)
    decision = decide(host, 443, ALLOW, resolver)
    assert decision.reason is Reason.IP_LITERAL
    assert resolver.calls == []


@pytest.mark.parametrize("port", [80, 22, 6379, 8443, 0, 65535])
def test_only_port_443(port: int) -> None:
    # Covers: FR-NET-004
    decision = decide("api.anthropic.com", port, ALLOW, _Resolver(PUBLIC))
    assert decision.reason is Reason.PORT


BAD_ADDRESSES = [
    "127.0.0.1",
    "127.255.0.1",
    "10.1.2.3",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "0.0.0.0",  # noqa: S104 (an answer to refuse, not a bind address)
    "255.255.255.255",
    "224.0.0.1",
    "240.0.0.1",
    "198.18.0.1",
    "::1",
    "::",
    "fc00::1",
    "fd00:ec2::254",
    "fe80::1",
    "fe80::1%eth0",
    "fec0::1",
    "ff02::1",
    "ff0e::1",
    "::ffff:127.0.0.1",
    "::ffff:10.0.0.1",
    "64:ff9b::7f00:1",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b:1::a00:1",
    "::127.0.0.1",
    "2002:7f00:1::",
    "2001:db8::1",
    "not-an-address",
]


@pytest.mark.parametrize("address", BAD_ADDRESSES)
def test_a_name_resolving_to_a_non_public_address_is_blocked(address: str) -> None:
    # Covers: FR-NET-004, TH-10
    resolver = _Resolver({"pypi.org": [address]})
    assert decide("pypi.org", 443, ALLOW, resolver).reason is Reason.NOT_PUBLIC


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "10.0.0.5"])
def test_one_bad_address_among_good_ones_blocks_the_name(address: str) -> None:
    # Covers: FR-NET-004, TH-10
    resolver = _Resolver({"pypi.org": ["151.101.0.223", address, "2a04:4e42::223"]})
    decision = decide("pypi.org", 443, ALLOW, resolver)
    assert decision.reason is Reason.NOT_PUBLIC
    assert decision.addresses == ()


@pytest.mark.parametrize("answer", [None, []], ids=["error", "empty"])
def test_a_name_that_does_not_resolve_is_blocked(answer: list[str] | None) -> None:
    # Covers: FR-NET-004
    table = {} if answer is None else {"pypi.org": answer}
    assert decide("pypi.org", 443, ALLOW, _Resolver(table)).reason is Reason.UNRESOLVED


@pytest.mark.parametrize(
    "address",
    ["8.8.8.8", "151.101.0.223", "2606:4700::1", "::ffff:8.8.8.8", "64:ff9b::808:808"],
)
def test_public_addresses_pass(address: str) -> None:
    # Covers: TH-10 (helper)
    assert public(ipaddress.ip_address(address))


def test_the_built_in_names_need_no_policy() -> None:
    # Covers: FR-NET-002
    empty = Allowlist()
    assert empty.allows("api.anthropic.com")
    assert empty.allows("platform.claude.com")
    assert not empty.allows("claude.com")
    assert not empty.allows("x.api.anthropic.com")


@pytest.mark.parametrize(
    "text", ["10.0.0.1", "127.0.0.1", "169.254.1.1", "240.0.0.1", "::1", "fe80::1", "fc00::1"]
)
def test_stdlib_is_global_still_refuses_what_public_also_checks(text: str) -> None:
    # Covers: TH-10 (helper)
    # public() also checks these ranges itself, as a backup. If a Python update makes is_global
    # True for one of them, this fails: review public() before trusting the new behaviour.
    assert not ipaddress.ip_address(text).is_global
