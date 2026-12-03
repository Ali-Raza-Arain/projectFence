"""🧪 Every way a session can end, and what each command leaves running (T4.8; NFR-REL-001,
NFR-REL-005, NFR-SEC-002). Nothing is recovered here: the command itself must leave nothing.

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m sandbox tests/sandbox/test_endings.py -v

``update`` (downloads, the one allowed connection) and ``logout`` (deletes the real login) are
never run here.
"""

import contextlib
import ctypes
import os
import signal
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.sessions import records
from support.session_runner import GONE_SECONDS, WORK, Runner, wait_until

pytestmark = pytest.mark.sandbox

PR_SET_CHILD_SUBREAPER = 36


@pytest.fixture
def runner(tmp_path: Path) -> Iterator[Runner]:
    made = Runner(tmp_path)
    try:
        yield made
    finally:
        made.cleanup()


def _assert_ended(runner: Runner) -> None:
    runner.assert_nothing_runs()
    runner.assert_original_unchanged()
    assert runner.state() is records.State.ENDED
    assert (runner.workspace / WORK).read_text() == "work\n"


@pytest.mark.parametrize("agent_code", [0, 3])
def test_claude_code_exits(runner: Runner, agent_code: int) -> None:
    # Covers: NFR-REL-001, FR-SES-003, TH-19
    runner.script_that(f"exit {agent_code}")
    assert runner.finish("run") == 0, runner.output()
    _assert_ended(runner)


@pytest.mark.parametrize("name", ["SIGINT", "SIGTERM", "SIGHUP"])
def test_a_signal_ends_the_session(runner: Runner, name: str) -> None:
    # Covers: NFR-REL-001, FR-SES-003, TH-19
    runner.script_that(runner.forever)
    proc = runner.start("run")
    runner.wait_for_agent(proc)
    proc.send_signal(signal.Signals[name])
    assert proc.wait(timeout=60) == 128 + signal.Signals[name], runner.output()
    _assert_ended(runner)


@pytest.mark.parametrize("stage", ["copy", "gateway", "relay", "created"])
def test_an_error_before_the_agent_starts(runner: Runner, stage: str) -> None:
    # Covers: NFR-REL-001, FR-SES-003
    runner.script_that(runner.forever)
    assert runner.finish("run", fail_at=stage) != 0
    runner.assert_nothing_runs()
    runner.assert_original_unchanged()
    assert not runner.session_dir.exists()


def _children() -> dict[int, str]:
    """Live children of this test process: PID to command line."""
    found = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        with contextlib.suppress(OSError):
            data = (entry / "stat").read_text(errors="replace")
            state, parent = data[data.rindex(")") + 2 :].split()[:2]
            if int(parent) == os.getpid() and state != "Z":
                line = (entry / "cmdline").read_bytes().replace(b"\0", b" ")
                found[int(entry.name)] = line.decode(errors="replace")
    return found


@pytest.fixture
def adopts_orphans() -> Iterator[None]:
    """Orphaned processes become children of this process instead of the system's, so a process
    left behind by any command is seen, even one that detached itself."""
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0
    try:
        yield
    finally:
        libc.prctl(PR_SET_CHILD_SUBREAPER, 0, 0, 0, 0)


@pytest.mark.parametrize("command", ["init", "check", "list", "run"])
def test_each_command_leaves_no_process_and_opens_no_connection(
    runner: Runner, adopts_orphans: None, command: str
) -> None:
    # Covers: NFR-REL-005, NFR-SEC-002
    # Podman's own per-user pause process may start with its first use and stays until logout: it
    # is Podman's, not a session's. This call starts it before the baseline is taken.
    runner.containers()
    runner.script_that("exit 0")
    before = _children()
    assert runner.finish(command) == 0, runner.output()

    def new() -> dict[int, str]:
        return {pid: line for pid, line in _children().items() if pid not in before}

    wait_until(lambda: not new(), GONE_SECONDS)
    left = new()
    for pid in left:
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
    assert left == {}
    assert runner.made_connections() == []
