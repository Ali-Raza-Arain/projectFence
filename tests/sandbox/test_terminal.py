"""🧪 Keys typed in the terminal reach the agent unchanged (M4 review, FR-SBX-009).

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m sandbox tests/sandbox/test_terminal.py -v

Podman's default detach keys would hold back Ctrl+P, and Ctrl+P Ctrl+Q would end the session. A
script in place of Claude Code writes every byte it gets into the workspace.
"""

import contextlib
import os
import pty
import threading
import time
from pathlib import Path

import pytest

from projectfence.sessions import records
from support.session_runner import START_SECONDS, Runner, wait_until

pytestmark = pytest.mark.sandbox

KEYS = """#!/usr/bin/python3 -I
import os, tty
tty.setraw(0)
out = os.open("/workspace/keys", os.O_CREAT | os.O_WRONLY, 0o600)
while (key := os.read(0, 1)) not in (b"", b"x"):
    os.write(out, key)
"""
CTRL_P, CTRL_Q = b"\x10", b"\x11"


def _drain(terminal: int) -> None:
    with contextlib.suppress(OSError):  # the other end closed
        while os.read(terminal, 4096):
            pass


def test_ctrl_p_and_ctrl_q_reach_the_agent(tmp_path: Path) -> None:
    # Covers: FR-SBX-009
    runner = Runner(tmp_path)
    runner.script(KEYS)
    ours, theirs = pty.openpty()
    keys = runner.workspace / "keys"
    try:
        proc = runner.start("run", terminal=theirs)
        threading.Thread(target=_drain, args=(ours,), daemon=True).start()
        assert wait_until(keys.exists, START_SECONDS), "the agent did not start"
        time.sleep(0.5)  # let the attached terminal settle
        os.write(ours, CTRL_P)
        assert wait_until(lambda: keys.read_bytes() == CTRL_P, 5), "a single Ctrl+P is held back"
        os.write(ours, CTRL_P + CTRL_Q)
        assert wait_until(lambda: keys.read_bytes() == CTRL_P * 2 + CTRL_Q, 5)
        assert proc.poll() is None  # still attached
        os.write(ours, b"x")
        assert proc.wait(timeout=30) == 0
        assert runner.state() is records.State.ENDED
    finally:
        runner.cleanup()
        os.close(theirs)
        os.close(ours)
