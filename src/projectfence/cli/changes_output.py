"""The change set on the terminal (CLI_SPEC § 3.5). ``apply`` shows the same summary.

Every name is escaped to one line. The warnings come after the list of files, so a long list
cannot push them off the screen (owner decision 2026-12-19).
"""

import shlex
from collections.abc import Iterable, Mapping
from typing import TextIO

from projectfence.changes import Change, ChangeKind, ChangeSet
from projectfence.changes.diff import Diff, Style, human_size
from projectfence.cli.text import one_line
from projectfence.errors import ProjectFenceError
from projectfence.system.run import page

MAX_IGNORED = 20
MAX_WIDTH = 60  # one very long name may not push every count off the screen
_RESET = "\x1b[0m"
_COLOR = {
    Style.HEADER: "\x1b[1m",
    Style.HUNK: "\x1b[36m",
    Style.ADDED: "\x1b[32m",
    Style.DELETED: "\x1b[31m",
}


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _details(change: Change) -> str:
    parts = []
    if change.target is not None:
        parts.append(f"link -> {one_line(change.target)}")
    elif change.binary:
        parts.append(f"binary, {human_size(change.size)}")
    else:
        parts.append(f"+{change.lines_added} -{change.lines_deleted}")
    if change.mode_changed:
        if change.new_mode == "100755":
            parts.append("now executable")
        elif change.old_mode == "100755" and change.new_mode == "100644":
            parts.append("no longer executable")
        elif change.old_mode == "120000":
            parts.append("was a link")
    elif change.kind is ChangeKind.ADDED and change.new_mode == "100755":
        parts.append("executable")
    return ", ".join(parts)


def _table(rows: Iterable[tuple[str, str]]) -> list[str]:
    rows = list(rows)
    width = min(MAX_WIDTH, max((len(name) for name, _ in rows), default=0))
    return [f"  {name.ljust(width)}  {text}" for name, text in rows]


def ignored_lines(built: ChangeSet) -> list[str]:
    """The files left out because git ignores them (SESSION_SPEC § 7)."""
    if not built.ignored:
        return []
    lines = ["", "left out because git ignores them (apply never copies them):"]
    lines += [f"  {one_line(path)}" for path in built.ignored[:MAX_IGNORED]]
    if len(built.ignored) > MAX_IGNORED:
        lines.append(f"  +{len(built.ignored) - MAX_IGNORED} more")
    return lines


def summary(session_id: str, project: str, built: ChangeSet, diff: Diff) -> list[str]:
    """The lines of parts 1 to 3 of CLI_SPEC § 3.5. All of them are safe to print."""
    lines = [f"session {session_id} · project {one_line(project)}"]
    if built.changes:
        lines.append(
            f"{plural(len(built.changes), 'file')} changed"
            f" · {plural(built.lines_added, 'line')} added · {built.lines_deleted} removed"
        )
        rows = []
        for change in built.changes:
            name = one_line(change.path)
            if change.old_path is not None:
                name = f"{one_line(change.old_path)} => {name}"
            rows.append((f"{change.kind.value:<7}  {name}", _details(change)))
        lines += ["", *_table(rows)]
    else:
        lines.append("no changes")
    looked = [(one_line(c.path), c.host_code) for c in built.changes if c.host_code]
    if looked:
        lines += ["", "look closely: these files can run code later, or steer agents:"]
        lines += _table((name, why) for name, why in looked if why)
    if built.changes:
        lines += ["", "build files and scripts can run code too, when you use them"]
    if diff.hidden:
        lines += [
            "",
            "warning: invisible or control characters in added lines, shown as \\x.. or \\u..:",
        ]
        lines += [f"  {one_line(path)}" for path in diff.hidden]
    if built.refusals:
        lines += ["", "warning: apply will refuse this change set:"]
        lines += _table((one_line(r.path), r.reason.value) for r in built.refusals if r.path)
        lines += [f"  {r.reason.value}" for r in built.refusals if not r.path]
    lines += ignored_lines(built)
    return lines


def diff_lines(diff: Diff, *, color: bool) -> list[str]:
    if not color:
        return [text for _, text in diff.lines]
    return [
        f"{_COLOR[style]}{text}{_RESET}" if style in _COLOR else text for style, text in diff.lines
    ]


def show_in_pager(text: str, environ: Mapping[str, str], err: TextIO) -> bool:
    """Show ``text`` in ``PAGER`` (default ``less -R``). False if there is no pager to use.

    ``PAGER`` is split into arguments, never given to a shell. It gets a small environment.
    """
    wanted = environ.get("PAGER")
    try:
        command = shlex.split(wanted) if wanted is not None else ["less", "-R"]
        if not command:
            return False
        env = {name: environ[name] for name in ("PATH", "HOME", "TERM") if name in environ}
        env["LESS"] = environ.get("LESS", "R")  # a pager named as plain "less" shows color too
        page(command, text.encode("utf-8"), env=env)
    except (ProjectFenceError, ValueError, OSError):
        if wanted is not None:
            err.write("warning: the pager named in PAGER could not be started\n")
        return False
    return True
