"""``projectfence list [--all]`` (CLI_SPEC § 3.4, FR-SES-006, T4.6).

The table goes to stdout. With nothing to list, stdout stays empty and a message goes to stderr
(owner decision 2026-12-19).
"""

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO

from projectfence.cli.registry import Command
from projectfence.cli.text import one_line
from projectfence.errors import ExitCode
from projectfence.project import current_folder, find_root
from projectfence.sessions import records
from projectfence.sessions.listing import Listed, kept_sessions

HEADER = ("ID", "STARTED", "STATE", "CHANGED")
PROJECT = "PROJECT"
NONE_HERE = "no kept sessions for this project"
NONE = "no kept sessions"
UNKNOWN = "-"
MISSING = " (missing)"


def _started(created: str) -> str:
    return records.parse_timestamp(created).astimezone().strftime("%Y-%m-%d %H:%M")


def _changed(count: int | None) -> str:
    return UNKNOWN if count is None or count < 0 else str(count)


def _row(item: Listed, *, project: bool) -> tuple[str, ...]:
    record = item.record
    cells = (
        record.id,
        _started(record.created),
        record.state.value,
        _changed(record.changed_files),
    )
    if not project:
        return cells
    return (*cells, one_line(record.project_root) + (MISSING if item.project_missing else ""))


def render(items: Sequence[Listed], *, project: bool) -> str:
    """The table: CHANGED is right-aligned, and PROJECT comes last because paths are long."""
    header = (*HEADER, PROJECT) if project else HEADER
    rows = [header, *(_row(item, project=project) for item in items)]
    widths = [max(len(row[column]) for row in rows) for column in range(len(HEADER))]
    lines = []
    for row in rows:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=False)]
        cells[3] = row[3].rjust(widths[3])
        lines.append("  ".join([*cells, *row[len(HEADER) :]]) + "\n")
    return "".join(lines)


def list_sessions(
    root: Path | None, environ: Mapping[str, str], out: TextIO, err: TextIO
) -> ExitCode:
    """List the sessions of ``root``, or of every project if it is ``None``."""
    items = kept_sessions(environ, root)
    if items:
        out.write(render(items, project=root is None))
    else:
        err.write((NONE if root is None else NONE_HERE) + "\n")
    return ExitCode.OK


def run_list(args: argparse.Namespace) -> int:
    root = None if args.all else find_root(current_folder())
    return list_sessions(root, os.environ, sys.stdout, sys.stderr)


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--all", action="store_true", help="list the sessions of every project")


LIST = Command(
    name="list",
    summary="list the kept sessions of this project",
    handler=run_list,
    configure=_configure,
)
