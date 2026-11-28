"""Opt-in gate for tests that need the real sandbox runtime (TESTING_STRATEGY § 2).

Only tests that carry a ``sandbox`` or ``escape`` *marker* are gated. Test names and parametrize
IDs never count: a unit test whose ID happens to be "escape" must still run.

An opted-in run also needs the runtime check to pass: Podman, subordinate IDs and cgroup delegation
(owner decision 2026-12-19). The image and the pinned binary are not part of it, because the
``update`` test makes them. Nothing is checked unless the owner opted in (T4.7).
"""

from collections.abc import Callable, Iterable, Mapping
from typing import Protocol

import pytest

from projectfence.envcheck import Status
from projectfence.sandbox.prerequisites import host_checks

OPT_IN_VARIABLE = "PROJECTFENCE_SANDBOX_TESTS"
RUNTIME_MARKERS = ("sandbox", "escape")


class _Item(Protocol):
    def get_closest_marker(self, name: str) -> object | None: ...

    def add_marker(self, marker: pytest.MarkDecorator) -> None: ...


def sandbox_tests_enabled(environ: Mapping[str, str]) -> bool:
    """Return True only when the owner opted in with ``PROJECTFENCE_SANDBOX_TESTS=1``."""
    return environ.get(OPT_IN_VARIABLE) == "1"


def runtime_problem(environ: Mapping[str, str]) -> str | None:
    """Why this machine cannot run the sandbox tests, or ``None``."""
    failed = [row for row in host_checks(environ) if row.status is Status.FAIL]
    return "; ".join(f"{row.name}: {row.detail}" for row in failed) or None


def apply_runtime_gate(
    items: Iterable[_Item],
    environ: Mapping[str, str],
    problem: Callable[[Mapping[str, str]], str | None] = runtime_problem,
) -> None:
    """Skip every test marked ``sandbox`` or ``escape``, unless the owner opted in and the
    runtime check passes."""
    marked = [
        item
        for item in items
        if any(item.get_closest_marker(name) is not None for name in RUNTIME_MARKERS)
    ]
    if not marked:
        return
    if not sandbox_tests_enabled(environ):
        reason: str | None = f"needs the real runtime; set {OPT_IN_VARIABLE}=1 to run"
    else:
        found = problem(environ)
        reason = None if found is None else f"the runtime check failed: {found}"
    if reason is not None:
        for item in marked:
            item.add_marker(pytest.mark.skip(reason=reason))
