"""Terminal rules shared by every command (CLI_SPEC § 1): color and confirmations (T1.4)."""

import contextlib
import sys
import termios
from collections.abc import Mapping, Sequence
from typing import TextIO

from projectfence.cli.text import one_line
from projectfence.errors import Category, ProjectFenceError

YES_ANSWERS = frozenset({"y", "yes"})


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


def is_terminal(stream: TextIO) -> bool:
    """A closed or broken stream is not a terminal."""
    try:
        return stream.isatty()
    except (OSError, ValueError):
        return False
