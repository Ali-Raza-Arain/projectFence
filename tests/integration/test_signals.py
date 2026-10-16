"""Real signals sent to a running command (T1.7 acceptance).

Each test starts ``tests/support/signal_target.py`` as its own process, waits until it has
created its resources, sends a signal, and checks the teardown order, the exit code and stderr.
"""

import contextlib
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

TARGET = Path(__file__).parent.parent / "support" / "signal_target.py"


@contextlib.contextmanager
def _started(log: Path, *modes: str) -> Iterator["subprocess.Popen[str]"]:
    """Start the target and wait until it is ready. It is killed if the test fails."""
    with subprocess.Popen(
        [sys.executable, str(TARGET), str(log), *modes],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        try:
            assert proc.stdout is not None
            assert proc.stdout.readline() == "ready\n"
            yield proc
        finally:
            if proc.poll() is None:
                proc.kill()


def _wait_for(log: Path, line: str) -> None:
    deadline = time.monotonic() + 10
    while line not in log.read_text().splitlines():
        assert time.monotonic() < deadline, f"never saw {line!r}"
        time.sleep(0.02)


@pytest.mark.parametrize(
    ("signum", "name"),
    [(signal.SIGINT, "SIGINT"), (signal.SIGTERM, "SIGTERM"), (signal.SIGHUP, "SIGHUP")],
)
def test_each_signal_tears_down_in_reverse_order_and_exits_128_plus_n(
    tmp_path: Path, signum: signal.Signals, name: str
) -> None:
    # Covers: FR-SES-003 (part), NFR-REL-001 (part), CLI_SPEC § 2 (128+n)
    log = tmp_path / "log"
    with _started(log) as proc:
        proc.send_signal(signum)
        _, err = proc.communicate(timeout=10)
    assert proc.returncode == 128 + signum
    assert err.splitlines() == [
        f"error: interrupted by {name}",
        "  fix: run the command again when you are ready",
    ]
    assert log.read_text().splitlines() == [
        "create a",
        "create b",
        "create c",
        "undo c",
        "undo b",
        "undo a",
    ]


def test_a_second_signal_never_cuts_the_teardown_short(tmp_path: Path) -> None:
    # Covers: NFR-REL-001 (part), FR-SES-003 (part)
    log = tmp_path / "log"
    with _started(log, "slow") as proc:
        proc.send_signal(signal.SIGINT)
        _wait_for(log, "b waits")
        proc.send_signal(signal.SIGTERM)
        proc.send_signal(signal.SIGINT)
        _, err = proc.communicate(timeout=10)
    assert proc.returncode == 128 + signal.SIGINT  # the first signal decides
    assert err.splitlines()[0] == "error: interrupted by SIGINT"
    assert log.read_text().splitlines()[3:] == ["undo c", "undo b", "b waits", "b done", "undo a"]


def test_a_failing_teardown_step_is_reported_not_swallowed(tmp_path: Path) -> None:
    # Covers: NFR-REL-001 (part), CLI_SPEC § 2 (both reported, first code)
    log = tmp_path / "log"
    with _started(log, "fail") as proc:
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=10)
    assert proc.returncode == 128 + signal.SIGTERM
    assert err.splitlines() == [
        "error: interrupted by SIGTERM",
        "  fix: run the command again when you are ready",
        "error: cleanup failed; still there: resource b",
        "  fix: remove them by hand",
    ]
    assert log.read_text().splitlines()[3:] == ["undo c", "undo b", "undo a"]


def test_a_signal_during_teardown_after_success_waits_for_the_teardown(tmp_path: Path) -> None:
    # Covers: NFR-REL-001 (part), FR-SES-003 (part)
    log = tmp_path / "log"
    with _started(log, "finish", "slow") as proc:
        _wait_for(log, "b waits")
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=10)
    assert proc.returncode == 128 + signal.SIGTERM
    assert err.splitlines()[0] == "error: interrupted by SIGTERM"
    assert log.read_text().splitlines()[3:] == ["undo c", "undo b", "b waits", "b done", "undo a"]


def test_a_second_signal_never_cuts_the_commands_own_cleanup_short(tmp_path: Path) -> None:
    # Covers: NFR-REL-001 (part), FR-SES-003 (part)
    log = tmp_path / "log"
    with _started(log, "local") as proc:
        proc.send_signal(signal.SIGINT)
        _wait_for(log, "local waits")
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=10)
    assert proc.returncode == 128 + signal.SIGINT
    assert err.splitlines()[0] == "error: interrupted by SIGINT"
    assert log.read_text().splitlines()[3:] == [
        "local waits",
        "local done",
        "undo c",
        "undo b",
        "undo a",
    ]
