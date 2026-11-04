"""The runtime-prerequisites interface (CLI_SPEC § 3.2; implemented in M4).

M4 adds a Podman implementation: Podman, subordinate IDs, delegated cgroup controllers, the
sandbox image and the pinned Claude Code binary. Until then ``NotYetChecked`` says so in one
``warn`` row (owner decision 2026-12-07), so the output never suggests they were checked.
"""

from typing import Protocol

from projectfence.envcheck.checks import Check, Status


class RuntimeChecks(Protocol):
    def checks(self) -> list[Check]:
        """One row per runtime prerequisite. Must not change the system (FR-ENV-003)."""
        ...


class NotYetChecked:
    def checks(self) -> list[Check]:
        return [
            Check(
                Status.WARN,
                "runtime",
                "not checked yet (arrives in M4)",
                "nothing to do now; this version cannot start a sandbox yet",
            )
        ]
