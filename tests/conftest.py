"""Test configuration: skip runtime tests unless the owner opts in (NFR-MNT-002)."""

import os
from collections.abc import Iterator

import pytest

from support.markers import apply_runtime_gate

pytest_plugins = ["pytester"]  # used to test the gate itself (tests/unit/test_project_setup.py)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    apply_runtime_gate(items, os.environ)


@pytest.fixture(autouse=True)
def _private_data_folders(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Keep every test away from the real ProjectFence data and logs (T4.4: every command but
    ``check`` now recovers sessions first). Sandbox and escape tests keep the real folders,
    because Podman stores its images under ``XDG_DATA_HOME``."""
    if any(request.node.get_closest_marker(name) for name in ("sandbox", "escape")):
        yield
        return
    root = tmp_path_factory.mktemp("xdg")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_DATA_HOME", str(root / "data"))
        patch.setenv("XDG_STATE_HOME", str(root / "state"))
        yield
