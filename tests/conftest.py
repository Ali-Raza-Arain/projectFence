"""Test configuration: skip runtime tests unless the owner opts in (NFR-MNT-002)."""

import os

import pytest

from support.markers import apply_runtime_gate

pytest_plugins = ["pytester"]  # used to test the gate itself (tests/unit/test_project_setup.py)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    apply_runtime_gate(items, os.environ)
