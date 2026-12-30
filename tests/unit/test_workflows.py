"""The GitHub workflows keep their safety settings: pinned actions, read-only tokens, and a PyPI
upload that only an approved version tag can reach."""

# Covers: NFR-MNT-002 (part)

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

GITHUB = Path(__file__).resolve().parents[2] / ".github"
WORKFLOWS = sorted((GITHUB / "workflows").glob("*.y*ml"))
RELEASE = GITHUB / "workflows/release.yml"
PINNED_ACTION = re.compile(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}")
PINNED_TOOL = re.compile(r"[A-Za-z0-9._-]+==[^\s;]+ --hash=sha256:[0-9a-f]{64}")


def _load(path: Path) -> dict[Any, Any]:
    data = yaml.safe_load(path.read_text())
    assert isinstance(data, dict)
    return data


def _triggers(data: dict[Any, Any]) -> dict[str, Any]:
    on = data[True]  # YAML 1.1 reads the key `on` as true
    assert isinstance(on, dict)
    return on


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_every_workflow_is_read_only_and_pinned(path: Path) -> None:
    data = _load(path)
    assert data["permissions"] == {"contents": "read"}
    # These triggers give code from a stranger's pull request a token that can write.
    assert not {"pull_request_target", "workflow_run"} & set(_triggers(data))
    for name, job in data["jobs"].items():
        assert job["runs-on"] == "ubuntu-24.04", name  # never a self-hosted runner
        for step in job["steps"]:
            if "uses" in step:
                assert PINNED_ACTION.fullmatch(step["uses"]), f"{name}: {step['uses']}"
            # A tag or branch name pasted into a script would run as code.
            assert "${{" not in step.get("run", ""), name
    assert "secrets." not in path.read_text()
    assert "PROJECTFENCE_SANDBOX_TESTS: " not in path.read_text()


def test_only_the_publish_job_gets_more_permissions() -> None:
    for path in WORKFLOWS:
        for name, job in _load(path)["jobs"].items():
            expected = {"id-token": "write"} if (path, name) == (RELEASE, "publish") else None
            assert job.get("permissions") == expected, f"{path.name}: {name}"


def test_publishing_needs_a_version_tag_the_checks_and_an_approval() -> None:
    data = _load(RELEASE)
    assert _triggers(data) == {"push": {"tags": ["v*"]}, "workflow_dispatch": None}
    publish = data["jobs"]["publish"]
    assert publish["if"] == "github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')"
    assert set(publish["needs"]) == {"test", "build", "verify"}
    assert publish["environment"]["name"] == "pypi"
    assert not any("run" in step for step in publish["steps"])  # no script next to the PyPI token


def test_a_release_runs_the_checks_of_ci() -> None:
    runs = {step.get("run") for step in _load(RELEASE)["jobs"]["test"]["steps"]}
    ci = {step.get("run") for step in _load(GITHUB / "workflows/ci.yml")["jobs"]["check"]["steps"]}
    makes = {run for run in ci if run and run.startswith("make ")}
    assert makes >= {"make install", "make check", "make trace"}
    assert makes <= runs


def test_the_build_tools_are_pinned_by_hash() -> None:
    lines = (GITHUB / "release-tools.txt").read_text().splitlines()
    tools = [line for line in lines if line and not line.startswith("#")]
    assert {"build", "hatchling", "twine"} <= {line.split("==")[0] for line in tools}
    for line in tools:
        assert PINNED_TOOL.fullmatch(line), line
    steps = [step.get("run", "") for step in _load(RELEASE)["jobs"]["build"]["steps"]]
    assert any("--require-hashes" in run and ".github/release-tools.txt" in run for run in steps)
    assert "python -m build --no-isolation" in steps
