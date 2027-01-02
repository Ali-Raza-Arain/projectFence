"""The terminal after a Claude Code that could not clean up after itself (T7.3)."""

import io
import os
import pty
import select
import termios
import tty
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TextIO

import pytest

from projectfence.cli.terminal import RESET, SavedTerminal


@dataclass
class Pty:
    """A real pseudo-terminal: ``screen`` is the user's side, ``stream`` the program's."""

    screen: int
    stream: TextIO

    def shown(self) -> bytes:
        ready, _, _ = select.select([self.screen], [], [], 2)
        return os.read(self.screen, 4096) if ready else b""

    def has_input(self) -> bool:
        return bool(select.select([self.stream.fileno()], [], [], 0.2)[0])


@pytest.fixture
def terminal() -> Iterator[Pty]:
    screen, program = pty.openpty()
    stream = os.fdopen(os.dup(program), "w")
    yield Pty(screen, stream)
    stream.close()
    os.close(program)
    os.close(screen)


def test_restore_gives_back_the_terminal(terminal: Pty) -> None:
    # Covers: FR-SBX-009 (part), FR-NET-009 (part)
    descriptor = terminal.stream.fileno()
    before = termios.tcgetattr(descriptor)
    saved = SavedTerminal(terminal.stream, (terminal.stream,))
    tty.setraw(descriptor)
    os.write(terminal.screen, b"\x1b[<35;186;2M")  # a mouse report nobody has read
    assert terminal.has_input()
    saved.restore()
    assert termios.tcgetattr(descriptor) == before
    assert not terminal.has_input()  # the shell never sees it
    assert terminal.shown() == RESET.encode()


@pytest.mark.parametrize("mode", [1000, 1002, 1003, 1006, 1004, 2004, 1049])
def test_every_mode_a_full_screen_program_sets_is_switched_off(mode: int) -> None:
    # Covers: FR-SBX-009 (part)
    assert f"\x1b[?{mode}l" in RESET


def test_the_cursor_is_saved_before_the_screen_changes_back() -> None:
    # Covers: FR-SBX-009 (part)
    assert "\x1b[?25h" in RESET
    assert -1 < RESET.index("\x1b7") < RESET.index("\x1b[?1049l")


def test_output_that_is_not_a_terminal_gets_nothing(terminal: Pty) -> None:
    # Covers: FR-SBX-009 (part)
    to_file = io.StringIO()
    SavedTerminal(None, (to_file, None)).restore()
    assert to_file.getvalue() == ""
    SavedTerminal(None, (to_file, terminal.stream)).restore()  # stderr in a file: use stdout
    assert to_file.getvalue() == "" and terminal.shown() == RESET.encode()


def test_a_terminal_that_is_gone_is_no_error(terminal: Pty) -> None:
    # Covers: FR-SBX-009 (part), FR-SES-003 (part)
    saved = SavedTerminal(terminal.stream, (terminal.stream,))
    terminal.stream.close()
    saved.restore()
