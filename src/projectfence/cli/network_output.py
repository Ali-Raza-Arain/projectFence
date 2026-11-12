"""The blocked-attempts part of the session's end output (CLI_SPEC `run`, FR-NET-007, T3.4)."""

from projectfence.cli.text import one_line
from projectfence.sessions.network import Blocked

NO_HOST = "(bad request)"
OTHER_HOSTS = "(other hosts)"


def blocked_count(blocked: Blocked) -> str:
    """For the end line: "1 network attempt blocked", "3 network attempts blocked"."""
    noun = "attempt" if blocked.total == 1 else "attempts"
    return f"{blocked.total} network {noun} blocked"


def blocked_hosts(blocked: Blocked) -> str | None:
    """The line under it: "blocked: github.com (2), pypi.org (1), +3 more". None if nothing.
    Past the gateway's limit of distinct hosts, ", (other hosts) (N)" ends the line."""
    if not blocked.top and not blocked.other:
        return None
    parts = [f"{one_line(host) if host else NO_HOST} ({count})" for host, count in blocked.top]
    if blocked.more:
        parts.append(f"+{blocked.more} more")
    if blocked.other:
        parts.append(f"{OTHER_HOSTS} ({blocked.other})")
    return "blocked: " + ", ".join(parts)
