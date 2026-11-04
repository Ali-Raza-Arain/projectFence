"""The environment check (FR-ENV-001 to 004, FR-ENV-006; CLI_SPEC § 3.2, T2.10).

Each check returns ``Check`` rows: ``ok``, ``warn`` or ``fail``, a detail, and a fix for every
``warn`` or ``fail``. Nothing here changes the system (FR-ENV-003): files are only read, and
folders are tested with ``os.access``, never created. ``run`` will use the same checks
(FR-ENV-005, T4.5).

The sources (OS release, AppArmor label, git version) are parameters, so tests pass fakes.
"""

from projectfence.envcheck.checks import (
    MIN_GIT,
    Check,
    Sources,
    Status,
    exit_code,
    machine_checks,
)
from projectfence.envcheck.runtime import NotYetChecked, RuntimeChecks

__all__ = [
    "MIN_GIT",
    "Check",
    "NotYetChecked",
    "RuntimeChecks",
    "Sources",
    "Status",
    "exit_code",
    "machine_checks",
]
