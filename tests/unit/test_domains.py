"""Domain names in network.allow (T2.3): POLICY_SPEC § 6 accepted forms, rejected forms and
normalization, plus the loader wiring."""

import pytest

from projectfence.policy import PolicyError, parse
from projectfence.policy.domains import normalize, problem

KELVIN = chr(0x212A)  # lowercases to ASCII "k"
NUL = chr(0)
TAB = chr(9)
LONGEST = ".".join(["a" * 61] * 4) + ".abcde"  # 253 characters, the most DNS allows

# (text, normal form)
ACCEPTED = [
    ("pypi.org", "pypi.org"),
    ("files.pythonhosted.org", "files.pythonhosted.org"),
    ("*.githubusercontent.com", "*.githubusercontent.com"),
    ("PyPI.ORG", "pypi.org"),
    ("pypi.org.", "pypi.org"),
    ("*.GitHub.COM.", "*.github.com"),
    ("localhost", "localhost"),
    ("*.com", "*.com"),
    ("xn--bcher-kva.example", "xn--bcher-kva.example"),
    ("a-b.c0", "a-b.c0"),
    ("1password.com", "1password.com"),
    ("a" * 63 + ".org", "a" * 63 + ".org"),
    (LONGEST, LONGEST),
]

# (text, the start of the message)
REJECTED = [
    # scheme, port, path
    ("https://pypi.org", "domain may not contain a scheme"),
    ("HTTPS://pypi.org", "domain may not contain a scheme"),
    ("pypi.org:443", "domain may not contain a port"),
    ("pypi.org/simple", "domain may not contain a path"),
    ("pypi.org/", "domain may not contain a path"),
    # IP addresses (FR-NET-004)
    ("1.2.3.4", "IP addresses are not allowed"),
    ("1.2.3.4.", "IP addresses are not allowed"),
    ("1.2.3.4:443", "IP addresses are not allowed"),
    ("::1", "IP addresses are not allowed"),
    ("fe80::1", "IP addresses are not allowed"),
    ("::ffff:127.0.0.1", "IP addresses are not allowed"),
    ("[::1]", "IP addresses are not allowed"),
    ("[::1]:443", "IP addresses are not allowed"),
    ("127.1", "the last label must start with a letter"),
    ("2130706433", "the last label must start with a letter"),
    ("0x7f000001", "the last label must start with a letter"),
    ("0x7f.0.0.1", "the last label must start with a letter"),
    ("1.2.3.0x4", "the last label must start with a letter"),
    ("example.123", "the last label must start with a letter"),
    # "*" anywhere but the leading "*."
    ("*", "'*' is allowed only as a leading '*.'"),
    ("*.", "'*' is allowed only as a leading '*.'"),
    ("*.*.com", "'*' is allowed only as a leading '*.'"),
    ("**.com", "'*' is allowed only as a leading '*.'"),
    ("*example.com", "'*' is allowed only as a leading '*.'"),
    ("foo*.example.com", "'*' is allowed only as a leading '*.'"),
    ("example.*", "'*' is allowed only as a leading '*.'"),
    ("a.*.example.com", "'*' is allowed only as a leading '*.'"),
    # labels that are not valid DNS labels
    (".", "domain is empty"),
    ("*..", "domain is empty"),
    ("pypi..org", "domain has an empty label"),
    ("pypi.org..", "domain has an empty label"),
    (".pypi.org", "domain has an empty label"),
    ("*..pypi.org", "domain has an empty label"),
    ("my_host.example", "domain has a character that is not allowed"),
    ("pypi org", "domain has a character that is not allowed"),
    ("user@pypi.org", "domain has a character that is not allowed"),
    ("pypi.org?x", "domain has a character that is not allowed"),
    ("pypi.org#x", "domain has a character that is not allowed"),
    ("pypi.org" + NUL, "domain has a character that is not allowed"),
    ("pypi" + TAB + ".org", "domain has a character that is not allowed"),
    ("a" * 64 + ".org", "a label is longer than 63 characters"),
    ("-pypi.org", "a label may not start or end with '-'"),
    ("pypi-.org", "a label may not start or end with '-'"),
    ("pypi.org-", "a label may not start or end with '-'"),
    (LONGEST + "f", "domain is longer than 253 characters"),
    # non-ASCII, checked before lowercasing
    (KELVIN + ".example", "domain may contain only ASCII characters"),
    ("bücher.example", "domain may contain only ASCII characters"),
]


def test_the_longest_name_is_253_characters() -> None:
    # Covers: FR-POL-004 (helper)
    assert len(LONGEST) == 253


@pytest.mark.parametrize(("text", "normal"), ACCEPTED)
def test_accepted_forms_are_normalized(text: str, normal: str) -> None:
    # Covers: FR-POL-004 (part), FR-NET-003 (part)
    assert problem(text) is None
    assert normalize(text) == normal


@pytest.mark.parametrize(("text", "message"), REJECTED)
def test_rejected_forms_name_the_problem(text: str, message: str) -> None:
    # Covers: FR-POL-004 (part), FR-NET-004 (part)
    found = problem(text)
    assert found is not None
    assert found[0].startswith(message)
    assert found[1]
    with pytest.raises(ValueError, match=r"^not an accepted domain$"):
        normalize(text)


def test_messages_never_repeat_the_text() -> None:
    # Covers: FR-POL-005 (part)
    for text, _ in REJECTED:
        found = problem(text)
        assert found is not None
        if len(text) > 2:
            assert text not in found[0] + found[1]


def test_the_loader_checks_and_normalizes_every_domain() -> None:
    # Covers: FR-POL-004 (part), FR-POL-005 (part), FR-NET-003 (part)
    policy = parse(
        "version: 1\nnetwork:\n  allow:\n    - PyPI.org.\n    - '*.GitHubUserContent.com'\n",
        host_cpus=4,
        host_top=None,
    )
    assert policy.allow == ("pypi.org", "*.githubusercontent.com")


def test_the_loader_reports_every_bad_domain_with_its_line() -> None:
    # Covers: FR-POL-005 (part), FR-NET-004 (part)
    text = (
        "version: 1\n"
        "network:\n"
        "  allow:\n"
        "    - pypi.org\n"
        "    - https://example.com\n"
        "    - 10.0.0.1\n"
        "    - '*.*.example.com'\n"
    )
    with pytest.raises(PolicyError) as caught:
        parse(text, host_cpus=4, host_top=None)
    reports = caught.value.reports()
    assert [line for line, _ in reports] == [
        ".projectfence.yaml:5: network.allow[1]: domain may not contain a scheme ('://')",
        ".projectfence.yaml:6: network.allow[2]: IP addresses are not allowed; direct IP "
        "connections are always blocked",
        ".projectfence.yaml:7: network.allow[3]: '*' is allowed only as a leading '*.'",
    ]
    assert reports[1][1] == "use the host name instead"
