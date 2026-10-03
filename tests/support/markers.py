"""Opt-in gate for tests that need the real sandbox runtime (TESTING_STRATEGY § 2).

Only tests that carry a ``sandbox`` or ``escape`` *marker* are gated. Test names and parametrize
IDs never count: a unit test whose ID happens to be "escape" must still run.

The runtime-availability half of the gate is added with the runtime check (T4.7).
"""

from collections.abc import Iterable, Mapping
from typing import Protocol

import pytest

OPT_IN_VARIABLE = "PROJECTFENCE_SANDBOX_TESTS"
RUNTIME_MARKERS = ("sandbox", "escape")


class _Item(Protocol):
    def get_closest_marker(self, name: str) -> object | None: ...

    def add_marker(self, marker: pytest.MarkDecorator) -> None: ...


def sandbox_tests_enabled(environ: Mapping[str, str]) -> bool:
    """Return True only when the owner opted in with ``PROJECTFENCE_SANDBOX_TESTS=1``."""
    return environ.get(OPT_IN_VARIABLE) == "1"


def apply_runtime_gate(items: Iterable[_Item], environ: Mapping[str, str]) -> None:
    """Skip every test marked ``sandbox`` or ``escape``, unless the owner opted in."""
    if sandbox_tests_enabled(environ):
        return
    skip = pytest.mark.skip(reason=f"needs the real runtime; set {OPT_IN_VARIABLE}=1 to run")
    for item in items:
        if any(item.get_closest_marker(name) is not None for name in RUNTIME_MARKERS):
            item.add_marker(skip)
