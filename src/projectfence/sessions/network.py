"""The session's network step (SESSION_SPEC § 3 steps 7 and 10, T3.4).

- ``start`` starts the gateway before anything that runs the agent. It is registered with the
  tracker before it exists, so it is torn down after every resource registered later (the
  sandbox), and its folder is removed. If it does not become ready, it raises exit 6 and the
  session goes no further (FR-NET-008, NFR-SEC-003).
- A gateway that cannot be stopped is a tracker leftover: exit 8, named by its socket path.
- ``Tripwire`` remembers the first forbidden attempt, for a policy that ends the session on one
  (``network.on_block``, D70). The gateway's thread sets it; the session waits for it.
- ``summarize`` turns the gateway's blocked counts into the end-of-session numbers (FR-NET-007).
"""

import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from projectfence.gateway import Allowlist
from projectfence.gateway.server import Audit, Gateway
from projectfence.system.tracker import TRACKER, Tracker

TOP_HOSTS = 5


class Tripwire:
    """The first forbidden attempt of a session. ``host`` is raw text: escape it to print."""

    def __init__(self) -> None:
        self.event = threading.Event()
        self.first: tuple[str, int] | None = None

    def trip(self, host: str, port: int) -> None:
        """Called only from the gateway's one thread. ``first`` is set before the event."""
        if self.first is None:
            self.first = (host, port)
        self.event.set()


def start(
    environ: Mapping[str, str],
    session: str,
    policy_allow: Iterable[str],
    audit: Audit,
    *,
    tripwire: Tripwire | None = None,
    tracker: Tracker = TRACKER,
) -> Gateway:
    """Start the session's gateway; it listens when this returns. Raises ``ProjectFenceError``:
    exit 5 for an unusable ``XDG_RUNTIME_DIR``, exit 6 when the gateway does not start."""
    return Gateway.start(
        environ,
        session,
        Allowlist(policy_allow),
        audit,
        on_forbidden=tripwire.trip if tripwire is not None else None,
        tracker=tracker,
    )


@dataclass(frozen=True)
class Blocked:
    """Blocked attempts: the total, the most-blocked hosts (at most ``TOP_HOSTS``, most first,
    then by name), how many other counted hosts there were, and the attempts to hosts past the
    gateway's limit of distinct hosts (``other``). A host of "" is a request without one. Hosts
    are raw text: escape them before showing them."""

    total: int
    top: tuple[tuple[str, int], ...]
    more: int
    other: int = 0


def summarize(counts: Mapping[str, int], other: int = 0) -> Blocked:
    """``counts`` and ``other`` are ``Gateway.blocked()`` and ``Gateway.blocked_other()``."""
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    more = max(0, len(ranked) - TOP_HOSTS)
    return Blocked(sum(counts.values()) + other, tuple(ranked[:TOP_HOSTS]), more, other)
