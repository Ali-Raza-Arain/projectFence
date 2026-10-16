"""main() tears down the tracker after every command and reports cleanup failures (T1.7)."""

import argparse
import signal
from collections.abc import Callable
from pathlib import Path

import pytest

import projectfence.cli as cli
from projectfence.cli import main
from projectfence.cli.registry import Command
from projectfence.errors import Category, ExitCode, ProjectFenceError
from projectfence.system.tracker import TRACKER


def _command(monkeypatch: pytest.MonkeyPatch, body: Callable[[], int]) -> None:
    def handler(args: argparse.Namespace) -> int:
        return body()

    monkeypatch.setattr(cli, "COMMANDS", [Command("work", "does work", handler)])


def _failing_undo() -> None:
    raise PermissionError("message with a secret, never shown")


def _lines(err: str) -> list[str]:
    return err.splitlines()


def test_teardown_runs_after_a_successful_command(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: NFR-REL-001 (part), FR-SES-003 (part)
    log: list[str] = []

    def body() -> int:
        TRACKER.register("a", lambda: log.append("a"))
        TRACKER.register("b", lambda: log.append("b"))
        return ExitCode.OK

    _command(monkeypatch, body)
    assert main(["work"]) == ExitCode.OK
    assert log == ["b", "a"]
    assert TRACKER.pending() == []


def test_only_a_cleanup_failure_gives_exit_8_and_names_what_is_left(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (8 CLEANUP)
    def body() -> int:
        TRACKER.register("sandbox projectfence-x1", _failing_undo)
        return ExitCode.OK

    _command(monkeypatch, body)
    assert main(["work"]) == ExitCode.CLEANUP
    err = _lines(capsys.readouterr().err)
    assert err == [
        "error: cleanup failed; still there: sandbox projectfence-x1",
        "  fix: remove them by hand",
    ]


@pytest.mark.parametrize("kind", ["error", "returned", "bug"])
def test_after_another_error_both_are_reported_and_the_first_code_wins(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    kind: str,
) -> None:
    # Covers: CLI_SPEC § 2 (both reported, first code), NFR-REL-001 (part)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    log: list[str] = []

    def body() -> int:
        TRACKER.register("lock", lambda: log.append("lock"))
        TRACKER.register("gateway", _failing_undo)
        if kind == "error":
            raise ProjectFenceError("the sandbox stopped", "see the log", Category.SANDBOX)
        if kind == "bug":
            raise RuntimeError("boom")
        return ExitCode.REFUSED

    _command(monkeypatch, body)
    code = main(["work"])
    err = _lines(capsys.readouterr().err)
    assert log == ["lock"]  # the step after the failing one still ran
    assert err[-2:] == ["error: cleanup failed; still there: gateway", "  fix: remove them by hand"]
    assert "secret" not in "".join(err)
    if kind == "error":
        assert code == ExitCode.SANDBOX
        assert err[:2] == ["error: the sandbox stopped", "  fix: see the log"]
    elif kind == "bug":
        assert code == ExitCode.INTERNAL
        assert err[0].startswith("error: internal error") and len(err) == 4
    else:
        assert code == ExitCode.REFUSED  # the command's own code, not 8
        assert len(err) == 2


def test_the_signal_handlers_are_restored_after_main(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-SES-003 (part)
    before = {signum: signal.getsignal(signum) for signum in cli_signals()}
    _command(monkeypatch, lambda: ExitCode.OK)
    main(["work"])
    assert {signum: signal.getsignal(signum) for signum in cli_signals()} == before


def cli_signals() -> tuple[signal.Signals, ...]:
    return (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def test_the_handlers_are_active_while_the_command_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-SES-003 (part)
    seen: dict[int, object] = {}

    def body() -> int:
        seen.update({signum: signal.getsignal(signum) for signum in cli_signals()})
        return ExitCode.OK

    _command(monkeypatch, body)
    main(["work"])
    assert all(callable(handler) for handler in seen.values())
    assert seen[signal.SIGINT] is not signal.default_int_handler
