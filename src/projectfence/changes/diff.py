"""The readable diff (FR-REV-002, FR-REV-006, FR-REV-007, TH-12).

Git's text output for two trees (the baseline and ``ChangeSet.tree``) is turned into safe lines:
- every character a terminal could act on is escaped. A backslash stays as it is, so code reads
  normally (owner decision 2026-12-19); files whose added lines hold such characters are listed in
  ``Diff.hidden``, so an escape cannot pass for literal text;
- binary content is never printed, only its size;
- a symlink is shown as ``link -> <target>``.

A content line always starts with ``+``, ``-``, a space or a backslash, so a file cannot fake a
header.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from projectfence.changes.build import ChangeSet
from projectfence.system.text import escape_untrusted
from projectfence.workspace.baseline import baseline_git


class Style(Enum):
    HEADER = "header"
    HUNK = "hunk"
    ADDED = "added"
    DELETED = "deleted"
    PLAIN = "plain"


@dataclass(frozen=True)
class Diff:
    lines: tuple[tuple[Style, str], ...]
    hidden: tuple[str, ...]  # files whose added lines hold invisible or control characters


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} bytes" if size != 1 else "1 byte"
    for power, unit in ((1, "KiB"), (2, "MiB")):
        if size < 1024 ** (power + 1):
            return f"{size / 1024**power:.1f} {unit}"
    return f"{size / 1024**3:.1f} GiB"


def _safe(line: bytes) -> tuple[str, bool]:
    """``line`` for the terminal, and whether something had to be escaped. The carriage return of
    a Windows line end is shown, but does not count as hidden."""
    text = line.decode("utf-8", "surrogateescape")
    if text.replace("\t", "").isprintable():
        return text, False
    shown = escape_untrusted(text, keep_tabs=True, keep_backslash=True)
    body = text.removesuffix("\r")
    return shown, escape_untrusted(body, keep_tabs=True, keep_backslash=True) != body


def _render(data: bytes, sizes: dict[str, int], hidden: set[str]) -> Iterator[tuple[Style, str]]:
    in_header = link = False
    blob = ""
    for line in data.removesuffix(b"\n").split(b"\n") if data else []:
        if line.startswith(b"diff --git "):
            in_header, link, blob = True, False, ""
            yield Style.PLAIN, ""
            yield Style.HEADER, _safe(line)[0]
        elif line.startswith(b"@@"):
            in_header = False
            if not link:
                yield Style.HUNK, _safe(line)[0]
        elif in_header:
            if line.startswith(b"index "):  # index <old>..<new>[ <mode>]
                ids = line.split(b" ")[1].decode("ascii").split("..")
                blob = ids[0] if not ids[1].strip("0") else ids[1]
                link = link or line.endswith(b" 120000")
            elif line.startswith(b"Binary files "):
                yield Style.PLAIN, f"binary, {human_size(sizes.get(blob, 0))}"
            else:
                link = link or line.endswith(b"file mode 120000")
                yield Style.HEADER, _safe(line)[0]
        elif line.startswith(b"\\"):  # "\ No newline at end of file": true of every link
            if not link:
                yield Style.PLAIN, _safe(line)[0]
        else:
            text, odd = _safe(line)
            style = {"+": Style.ADDED, "-": Style.DELETED}.get(text[:1], Style.PLAIN)
            if odd and style is Style.ADDED:
                hidden.add(blob)
            yield style, f"{text[:1]}link -> {text[1:]}" if link else text


def readable(session_dir: Path, built: ChangeSet) -> Diff:
    """The diff of ``built``. Nothing is read from the workspace."""
    data = baseline_git(
        session_dir, ["diff", "--full-index", "--find-renames", "HEAD", built.tree, "--"]
    ).stdout
    sizes = {change.blob: change.size for change in built.changes}
    hidden: set[str] = set()
    lines = tuple(_render(data, sizes, hidden))
    return Diff(lines, tuple(c.path for c in built.changes if c.blob in hidden))
