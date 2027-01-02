"""A stand-in command for the signal tests (T1.7). Run as a script, never imported by pytest.

Usage: ``signal_target.py <log file> [slow] [fail]``. It registers resources a, b and c with the
tracker, writes ``ready`` to stdout and waits. Every create and undo is appended to the log.
``slow`` makes b's undo take a second, so a test can send a second signal during teardown.
``fail`` makes b's undo fail. ``finish`` makes the command return right after ``ready``, so a
signal can arrive during teardown after a successful command. ``local`` gives the command its own
slow ``finally`` block, so a second signal can arrive while the command unwinds.
"""

import argparse
import sys
import time
from pathlib import Path

import projectfence.cli as cli
from projectfence.cli.registry import Command
from projectfence.system.tracker import TRACKER

LOG = Path(sys.argv[1])
MODES = set(sys.argv[2:])


def _note(line: str) -> None:
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def _undo(name: str) -> None:
    _note(f"undo {name}")
    if name == "b" and "slow" in MODES:
        _note("b waits")
        time.sleep(1.0)
        _note("b done")
    if name == "b" and "fail" in MODES:
        raise OSError("simulated")


def _hold(args: argparse.Namespace) -> int:
    for name in "abc":
        TRACKER.register(f"resource {name}", lambda name=name: _undo(name))
        _note(f"create {name}")
    try:
        print("ready", flush=True)  # inside: the signal may come before the next line runs
        if "finish" in MODES:
            return 0
        time.sleep(60)
    finally:
        if "local" in MODES:
            _note("local waits")
            time.sleep(1.0)
            _note("local done")
    return 0


cli.COMMANDS.append(Command("hold", "registers resources and waits", _hold))
sys.exit(cli.main(["hold"]))
