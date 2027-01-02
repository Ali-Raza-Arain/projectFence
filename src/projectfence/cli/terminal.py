"""Terminal rules shared by every command (CLI_SPEC § 1): color and confirmations (T1.4)."""

import contextlib
import sys
import termios
from collections.abc import Mapping, Sequence
from typing import Any, TextIO

from projectfence.cli.text import one_line
from projectfence.errors import Category, ProjectFenceError

YES_ANSWERS = frozenset({"y", "yes"})

# What a full-screen program switches on and a killed one leaves on. Each part does nothing when it
# was not on. The cursor is saved first, because leaving the other screen also restores the cursor:
# without a saved one, a program that never left the normal screen would send it to the top.
RESET = (
    "\x1b[?2026l"  # show what was drawn (synchronized output)
    "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1005l\x1b[?1006l\x1b[?1015l"  # the mouse
    "\x1b[?1004l\x1b[?2004l\x1b[?2031l"  # reports of focus, paste and color scheme
    "\x1b7\x1b[r\x1b8"  # the whole screen scrolls again
    "\x1b[?1049l"  # back to the normal screen
    "\x1b[=0u\x1b[>4m"  # plain key codes
    "\x1b[?1l\x1b>"  # normal cursor keys and keypad
    "\x1b[0m\x1b[?25h"  # no color, and a visible cursor
    "\r\x1b[J"  # clear what is left below
)


def use_color(stream: TextIO | None, environ: Mapping[str, str]) -> bool:
    """Color only when ``stream`` is a terminal and ``NO_COLOR`` is not set (CLI_SPEC § 1)."""
    if "NO_COLOR" in environ or stream is None:
        return False
    try:
        return stream.isatty()
    except (OSError, ValueError):  # a closed or broken stream is not a terminal
        return False


def confirm(
    question: str,
    *,
    yes_flag: str | None = None,
    assume_yes: bool = False,
    stdin: TextIO | None = None,
    stderr: TextIO | None = None,
    details: Sequence[str] = (),
) -> bool:
    """Ask ``question`` on the terminal and return True only for ``y`` or ``yes``.

    - The default is no: an empty answer, end of input or anything else means no.
    - Without a terminal on stdin, it refuses with a usage error (exit 2). The fix names
      ``yes_flag`` when the command offers one.
    - ``assume_yes`` is for commands that offer ``--yes`` (only ``discard`` and ``logout`` in the
      MVP). ``apply`` must never pass it: it always asks a human (D39).
    - What was typed before the question is thrown away: an answer counts only if the question could
      be read first (owner decision 2026-12-20, M5 review).
    - The question is escaped, because it may contain names from a workspace.
    - ``details`` are lines shown before the question, each escaped to one line. They are shown
      only when there is a terminal to ask.
    """
    if assume_yes:
        return True
    stdin = sys.stdin if stdin is None else stdin
    stderr = sys.stderr if stderr is None else stderr
    if stdin is None or not is_terminal(stdin):
        fix = "run the command in a terminal"
        if yes_flag:
            fix += f", or pass {yes_flag}"
        raise ProjectFenceError(
            "this needs a confirmation, but there is no terminal to ask",
            fix,
            Category.USAGE,
        )
    _forget_input(stdin)
    if stderr is not None:
        for line in details:
            stderr.write(f"{one_line(line)}\n")
        stderr.write(f"{one_line(question)} [y/N] ")
        stderr.flush()
    answer = stdin.readline()
    return answer.strip().lower() in YES_ANSWERS


def _forget_input(stdin: TextIO) -> None:
    with contextlib.suppress(OSError, ValueError, termios.error):  # a test's fake terminal
        termios.tcflush(stdin.fileno(), termios.TCIFLUSH)


class SavedTerminal:
    """The terminal as it was before a full-screen program got it (FR-SBX-009).

    A program that is killed cannot switch its modes off: the shell would then show every mouse
    movement as text (T7.3)."""

    def __init__(self, stdin: TextIO | None, outputs: Sequence[TextIO | None]) -> None:
        self._stdin = stdin
        self._output = next((s for s in outputs if s is not None and is_terminal(s)), None)
        self._modes: list[Any] | None = None
        if stdin is not None and is_terminal(stdin):
            with contextlib.suppress(OSError, ValueError, termios.error):
                self._modes = termios.tcgetattr(stdin.fileno())

    def restore(self) -> None:
        """Never raises: the terminal may be gone (SIGHUP)."""
        if self._output is not None:
            with contextlib.suppress(OSError, ValueError):
                self._output.write(RESET)
                self._output.flush()
        if self._stdin is not None and self._modes is not None:
            with contextlib.suppress(OSError, ValueError, termios.error):
                # Also throws away the mouse reports that have already arrived.
                termios.tcsetattr(self._stdin.fileno(), termios.TCSAFLUSH, self._modes)


def is_terminal(stream: TextIO) -> bool:
    """A closed or broken stream is not a terminal."""
    try:
        return stream.isatty()
    except (OSError, ValueError):
        return False
