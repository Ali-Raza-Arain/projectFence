"""Domain names in ``network.allow`` (POLICY_SPEC § 6; FR-POL-004, FR-NET-003, FR-NET-004).

- **Accepted:** a host name such as ``pypi.org``, or ``*.`` followed by a domain, such as
  ``*.githubusercontent.com`` (any subdomain, not the bare domain; the gateway does the matching,
  T3.1).
- **Normalized:** lowercased (ASCII only), and one trailing dot removed.
- **Rejected** (``problem()``): non-ASCII text; a scheme, port or path; IP addresses, including
  bracketed IPv6 and numeric forms such as ``127.1`` or ``0x7f000001``, because the last label
  must start with a letter (no top-level domain starts with a digit); ``*`` anywhere other than
  the leading ``*.``; labels that are empty, longer than 63 characters, start or end with ``-``,
  or hold anything but ``a-z``, ``0-9`` and ``-``; names longer than 253 characters.

The checks use fixed character sets, never a regular expression built from the text. Messages
never repeat the text, so nothing from the policy file reaches the terminal unescaped.
"""

import ipaddress
import string

_LABEL_CHARS = frozenset(string.ascii_lowercase + string.digits + "-")
_HOST_ONLY = "write only the host name, such as 'pypi.org'"


def problem(text: str) -> tuple[str, str] | None:
    """``(message, fix)`` if ``text`` is not an accepted domain, else ``None``."""
    if not text.isascii():
        # Checked before lowercasing: str.lower() maps some non-ASCII letters (the Kelvin sign)
        # to ASCII ones.
        return (
            "domain may contain only ASCII characters",
            "write the name in its ASCII ('xn--') form",
        )
    name = _lower_strip(text)
    if "://" in name:
        return "domain may not contain a scheme ('://')", _HOST_ONLY
    if name.startswith("[") or _is_ip(name) or _is_ip(name.rsplit(":", 1)[0]):
        return (
            "IP addresses are not allowed; direct IP connections are always blocked",
            "use the host name instead",
        )
    if "/" in name:
        return "domain may not contain a path ('/')", _HOST_ONLY
    if ":" in name:
        return "domain may not contain a port (':')", _HOST_ONLY
    rest = name[2:] if name.startswith("*.") else name
    if "*" in rest:
        return (
            "'*' is allowed only as a leading '*.'",
            "write '*.example.com' to allow every subdomain of example.com",
        )
    return _name_problem(rest)


def normalize(text: str) -> str:
    """The normal form of an accepted domain. Raises ``ValueError`` for a rejected one."""
    if problem(text) is not None:
        raise ValueError("not an accepted domain")  # fail closed; the text is not repeated
    return _lower_strip(text)


def _lower_strip(text: str) -> str:
    name = text.lower()
    return name[:-1] if name.endswith(".") else name


def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def _name_problem(name: str) -> tuple[str, str] | None:
    if not name:
        return "domain is empty", "write a host name, such as 'pypi.org'"
    if len(name) > 253:
        return "domain is longer than 253 characters", "use a shorter host name"
    labels = name.split(".")
    for label in labels:
        if not label:
            return "domain has an empty label ('..')", "remove the extra '.'"
        if not set(label) <= _LABEL_CHARS:
            return (
                "domain has a character that is not allowed",
                "use only letters, digits, '-' and '.', such as 'pypi.org'",
            )
        if len(label) > 63:
            return "a label is longer than 63 characters", "use a real host name"
        if label.startswith("-") or label.endswith("-"):
            return "a label may not start or end with '-'", "use a real host name"
    if not labels[-1][0].isalpha():
        return (
            "the last label must start with a letter",
            "use a host name, such as 'pypi.org'; numeric names are IP addresses",
        )
    return None
