"""Real SIGKILLs for the apply, restore and discard tests (T5.6): no runtime, no cleanup, no luck.

``start`` forks, runs an action in the child, and kills the child right before its n-th change to
the disk: an audit hook sees every create, write-open, rename, delete, mkdir, symlink and chmod that
Python makes, in any module. So every state a kill can leave between two changes is tried, also
where no test thought of one. Changes made by git itself are not counted.
"""

import errno
import io
import os
import signal
import sys
from collections.abc import Callable
from typing import Any

_CHANGES = frozenset(
    {"os.rename", "os.remove", "os.rmdir", "os.mkdir", "os.symlink", "os.link", "os.chmod"}
)
_WRITES = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC
FINISHED = 0
FAILED = 1


class Terminal(io.StringIO):
    """A terminal with the given input. ``arm`` runs when the first line is read."""

    def __init__(self, text: str = "", arm: Callable[[], None] = lambda: None) -> None:
        super().__init__(text)
        self._arm = arm

    def isatty(self) -> bool:
        return True

    def readline(self, size: int | None = -1, /) -> str:
        self._arm()
        return super().readline()


class Killer:
    """Kills this process right before its ``step``-th change after ``arm``. Or, with ``full``, the
    disk is full instead: that change fails (``once``), or that one and all later ones (``on``).
    Deletions still work on a full disk."""

    def __init__(self, step: int, full: str | None = None) -> None:
        self._left = step
        self._full = full
        self._armed = False

    def arm(self) -> None:
        if not self._armed:
            self._armed = True
            sys.addaudithook(self._hook)

    def _hook(self, event: str, args: tuple[Any, ...]) -> None:
        if event in _CHANGES or (event == "open" and int(args[2] or 0) & _WRITES):
            self._left -= 1
            if self._full is None and self._left == 0:
                os.kill(os.getpid(), signal.SIGKILL)
            if self._full == "once" and self._left == 0:
                raise OSError(errno.ENOSPC, "disk full")
            if self._full == "on" and self._left <= 0 and event not in ("os.remove", "os.rmdir"):
                raise OSError(errno.ENOSPC, "disk full")


def start(step: int, action: Callable[[Killer], object], full: str | None = None) -> int:
    """Run ``action`` in a child that dies at ``step``. Returns the child's PID."""
    pid = os.fork()
    if pid:
        return pid
    code = FAILED  # only the child gets here, and it never returns into pytest
    try:
        action(Killer(step, full))
        code = FINISHED
    finally:
        os._exit(code)


def killed(pid: int) -> bool:
    """Wait for the child. False if it finished before its step came."""
    _, status = os.waitpid(pid, 0)
    if os.WIFSIGNALED(status):
        assert os.WTERMSIG(status) == signal.SIGKILL
        return True
    assert os.waitstatus_to_exitcode(status) == FINISHED, "the action failed by itself"
    return False
