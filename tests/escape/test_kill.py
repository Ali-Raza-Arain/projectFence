"""🧪 Kill ProjectFence with SIGKILL at each stage of ``run`` (T4.8, NFR-REL-002, TH-19).

SIGKILL leaves no time to clean up. The original must be unchanged, and the next command
(``list`` here) must remove everything: containers, processes and the gateway folder. Work the
agent did is kept; a session whose agent never started is removed. Owner-run:

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m escape tests/escape/test_kill.py -v
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.sessions import records
from support.session_runner import WORK, Runner

pytestmark = pytest.mark.escape


@pytest.fixture
def runner(tmp_path: Path) -> Iterator[Runner]:
    made = Runner(tmp_path)
    try:
        yield made
    finally:
        made.cleanup()


def _kill(runner: Runner, stage: str) -> None:
    proc = runner.start("run", stage="" if stage == "running" else stage)
    if stage == "running":
        runner.wait_for_agent(proc)
    else:
        runner.wait_for_stage(proc)
    proc.kill()
    proc.wait()


@pytest.mark.parametrize(
    ("stage", "left_before"),
    [("copy", 0), ("gateway", 0), ("relay", 1), ("created", 2)],
)
def test_killed_before_the_agent_starts(runner: Runner, stage: str, left_before: int) -> None:
    # Covers: NFR-REL-002, NFR-REL-001, FR-SES-004, FR-VER-003 (part), TH-19
    runner.script_that(runner.forever)
    _kill(runner, stage)
    runner.assert_original_unchanged()
    assert len(runner.containers()) == left_before  # control: there was something to remove
    assert runner.gateway_dir.exists() is (stage != "copy")
    assert runner.session_dir.exists()
    assert runner.finish("list") == 0, runner.output()
    runner.assert_nothing_runs()
    assert not runner.session_dir.exists()
    runner.assert_original_unchanged()


def test_killed_while_a_failed_start_is_cleaned_up(runner: Runner) -> None:
    # Covers: NFR-REL-002, FR-SES-004, TH-19
    runner.script_that(runner.forever)
    proc = runner.start("run", stage="failed", fail_at="created")
    runner.wait_for_stage(proc)
    proc.kill()
    proc.wait()
    assert runner.state() is records.State.FAILED
    assert len(runner.containers()) == 2  # control: the teardown had not started
    assert runner.finish("list") == 0, runner.output()
    runner.assert_nothing_runs()
    assert not runner.session_dir.exists()
    runner.assert_original_unchanged()


@pytest.mark.parametrize("stage", ["running", "teardown"])
def test_killed_once_the_agent_has_worked(runner: Runner, stage: str) -> None:
    # Covers: NFR-REL-002, NFR-REL-001, FR-SES-004, FR-VER-003 (part), TH-19
    runner.script_that(runner.forever if stage == "running" else "exit 0")
    _kill(runner, stage)
    runner.assert_original_unchanged()
    assert len(runner.containers()) == 2
    assert runner.state() is records.State.RUNNING
    assert runner.finish("list") == 0, runner.output()
    assert f"recovered session {runner.id}" in runner.output()
    runner.assert_nothing_runs()
    assert runner.state() is records.State.ENDED
    assert (runner.workspace / WORK).read_text() == "work\n"  # never lost (N1)
    runner.assert_original_unchanged()
    assert runner.id in records.session_ids(os.environ)
