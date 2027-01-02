"""``projectfence status`` (CLI_SPEC § 3.10, F-17, T7.4): the session, from a second terminal.

On a terminal it refreshes itself until the session ends or the user presses Ctrl+C. It draws on
the terminal's other screen, so the shell's own lines come back. Anywhere else it prints once.
"""

import argparse
import contextlib
import os
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from typing import TextIO

from projectfence.cli.network_output import blocked_count, blocked_hosts
from projectfence.cli.registry import Command
from projectfence.cli.terminal import is_terminal
from projectfence.cli.text import one_line
from projectfence.errors import ExitCode
from projectfence.project import current_folder, find_root
from projectfence.sessions import records
from projectfence.sessions.status import Snapshot, Watcher, find_running
from projectfence.workspace.live import MAX_ITEMS, LiveChange, LiveKind

REFRESH_SECONDS = 2.0
FALLBACK_SIZE = os.terminal_size((80, 24))
MIN_ROWS = 3  # of the list, however small the terminal is
_OPEN = "\x1b[?1049h\x1b[?25l"  # the other screen, no cursor
_CLOSE = "\x1b[?25h\x1b[?1049l"
_HOME = "\x1b[H"
_LINE_END = "\x1b[K\r\n"
_BELOW = "\x1b[J"


def _running_for(created: str, now: datetime) -> str:
    minutes = max(0, int((now - records.parse_timestamp(created)).total_seconds())) // 60
    if minutes < 1:
        return "less than a minute"
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60} min"


def _row(change: LiveChange) -> str:
    row = f"  {change.kind.value:<7}  {one_line(change.path)}"
    if change.path.endswith("/"):
        row += f"  ({change.files:,} file{'' if change.files == 1 else 's'})"
    return row


def _above(snapshot: Snapshot, now: datetime) -> list[str]:
    sid, look = snapshot.record.id, snapshot.look
    state = f"running for {_running_for(snapshot.record.created, now)}"
    counts = [f"{look.count(kind):,} {kind.value}" for kind in LiveKind]
    return [
        f"session {sid} · {state if snapshot.running else 'ended'}",
        " · ".join([*counts, blocked_count(snapshot.blocked)]),
    ]


def _below(snapshot: Snapshot) -> list[str]:
    sid, look = snapshot.record.id, snapshot.look
    lines = []
    hosts = blocked_hosts(snapshot.blocked)
    if hosts is not None:
        lines.append(hosts)
    if look.cut:
        lines.append(f"warning: more than {MAX_ITEMS:,} items; this list is not complete")
    if look.unread:
        lines.append(f"warning: {look.unread:,} files or folders could not be read")
    lines.append("This is a snapshot, and it counts files that git ignores too.")
    when = "After the session, the" if snapshot.running else "The"
    lines.append(f"{when} exact changes: projectfence review {sid}")
    return lines


def render(snapshot: Snapshot, now: datetime, height: int | None = None) -> list[str]:
    """The lines to show. With ``height``, the list is shortened so that all of it fits."""
    above, below = _above(snapshot, now), _below(snapshot)
    rows: Sequence[LiveChange] = snapshot.look.changes
    more = 0
    if height is not None:
        room = max(MIN_ROWS, height - len(above) - len(below) - 3)  # two empty lines, and the last
        if len(rows) > room:
            more = len(rows) - (room - 1)
            rows = rows[: room - 1]
    middle = [_row(change) for change in rows] or ["  no changes yet"]
    if more:
        middle.append(f"  +{more:,} more")
    return [*above, "", *middle, "", *below]


def fit(line: str, width: int) -> str:
    """Cut ``line`` to ``width`` columns. Wide characters (such as Chinese) take two."""
    used = 0
    for at, character in enumerate(line):
        used += 2 if unicodedata.east_asian_width(character) in "WF" else 1
        if used > width:
            return line[:at]
    return line


def _size(out: TextIO) -> os.terminal_size:
    try:
        size = os.get_terminal_size(out.fileno())
    except (OSError, ValueError):
        return FALLBACK_SIZE
    return size if size.columns > 0 and size.lines > 0 else FALLBACK_SIZE


@contextlib.contextmanager
def _other_screen(out: TextIO) -> Iterator[None]:
    """However the view ends, the shell's screen and cursor come back."""
    try:
        out.write(_OPEN)
        yield
    finally:
        with contextlib.suppress(OSError, ValueError):  # the terminal may be gone
            out.write(_CLOSE)
            out.flush()


def _write(out: TextIO, lines: Sequence[str]) -> None:
    out.write("".join(line + "\n" for line in lines))
    out.flush()


def show(
    watcher: Watcher, out: TextIO, *, live: bool, sleep: Callable[[float], None] = time.sleep
) -> None:
    """Print one snapshot, or, if ``live``, draw them until the session ends and print the last."""
    last = watcher.snapshot()
    if live and last is not None:
        with _other_screen(out):
            while last.running:
                size = _size(out)
                lines = render(last, datetime.now(UTC), size.lines)
                drawn = (fit(line, size.columns - 1) + _LINE_END for line in lines)
                out.write(_HOME + "".join(drawn) + _BELOW)
                out.flush()
                sleep(REFRESH_SECONDS)
                current = watcher.snapshot()
                if current is None:
                    break
                last = current
    if last is None:
        _write(out, ["the session has ended, and its workspace is gone"])
        return
    _write(out, render(last, datetime.now(UTC), _size(out).lines if live else None))


def run_status(args: argparse.Namespace) -> int:
    record = find_running(os.environ, find_root(current_folder()))
    live = is_terminal(sys.stdout) and os.environ.get("TERM", "dumb") != "dumb"
    show(Watcher(os.environ, record), sys.stdout, live=live)
    return ExitCode.OK


STATUS = Command(
    name="status",
    summary="show what the running session of this project has changed so far",
    handler=run_status,
    recovers=False,  # it only reads
)
