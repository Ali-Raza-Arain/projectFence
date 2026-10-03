"""T1.1: test markers, the opt-in gate, and the runtime dependency list."""

import re
from importlib.metadata import requires

import pytest

from support.markers import RUNTIME_MARKERS, sandbox_tests_enabled


def test_runtime_markers_are_registered(pytestconfig: pytest.Config) -> None:
    # Covers: NFR-MNT-002
    registered = {line.split(":", 1)[0] for line in pytestconfig.getini("markers")}
    assert set(RUNTIME_MARKERS) <= registered


@pytest.mark.parametrize(
    ("environ", "expected"),
    [
        ({}, False),
        ({"PROJECTFENCE_SANDBOX_TESTS": "0"}, False),
        ({"PROJECTFENCE_SANDBOX_TESTS": "true"}, False),
        ({"PROJECTFENCE_SANDBOX_TESTS": "1"}, True),
    ],
)
def test_runtime_tests_run_only_when_opted_in(environ: dict[str, str], expected: bool) -> None:
    # Covers: NFR-MNT-002
    assert sandbox_tests_enabled(environ) is expected


def test_runtime_dependencies_are_exactly_the_approved_ones() -> None:
    # Covers: NFR-MNT-003. A new runtime dependency needs an ADR, then this list changes.
    # Metadata normalizes names (PyYAML -> pyyaml), so compare normalized names.
    runtime = sorted(
        re.split(r"[\s<>=!~;\[]", req, maxsplit=1)[0].lower()
        for req in requires("projectfence") or []
        if "extra ==" not in req
    )
    assert runtime == ["pyyaml"]


# The gate itself, on real pytest items (a nested pytest run). Covers: NFR-MNT-002
_INNER_CONFTEST = """
import os
from support.markers import apply_runtime_gate

def pytest_configure(config):
    config.addinivalue_line("markers", "sandbox: needs the runtime")
    config.addinivalue_line("markers", "escape: needs the runtime")

def pytest_collection_modifyitems(config, items):
    apply_runtime_gate(items, os.environ)
"""

_INNER_TESTS = """
import pytest

@pytest.mark.sandbox
def test_marked_sandbox():
    pass

@pytest.mark.escape
def test_marked_escape():
    pass

@pytest.mark.parametrize("kind", ["escape", "sandbox", "plain"])
def test_unmarked_with_runtime_like_ids(kind):
    pass

def test_escape_and_sandbox_in_the_name_only():
    pass
"""


def test_gate_skips_only_marked_tests_without_opt_in(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-MNT-002. Names and parametrize IDs such as "escape" must never cause a skip.
    monkeypatch.delenv("PROJECTFENCE_SANDBOX_TESTS", raising=False)
    pytester.makeconftest(_INNER_CONFTEST)
    pytester.makepyfile(_INNER_TESTS)
    result = pytester.runpytest()
    result.assert_outcomes(passed=4, skipped=2)


def test_gate_runs_marked_tests_when_opted_in(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-MNT-002
    monkeypatch.setenv("PROJECTFENCE_SANDBOX_TESTS", "1")
    pytester.makeconftest(_INNER_CONFTEST)
    pytester.makepyfile(_INNER_TESTS)
    result = pytester.runpytest()
    result.assert_outcomes(passed=6)
