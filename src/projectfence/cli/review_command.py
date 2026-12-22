"""``projectfence review [id] [--stat]`` (CLI_SPEC § 3.5; FR-REV-001 to 007, T5.2).

It only reads: the workspace and the original are never changed (FR-REV-003). On a terminal the
summary is printed, then the summary and the diff open in the pager, so the summary is still there
afterwards (owner decision 2026-12-19). Otherwise everything goes to stdout.
"""

import argparse
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from projectfence.audit import AuditLog
from projectfence.changes import ChangeSet, change_set, readable
from projectfence.cli.changes_output import diff_lines, show_in_pager, summary
from projectfence.cli.registry import Command
from projectfence.cli.terminal import is_terminal, use_color
from projectfence.errors import ExitCode
from projectfence.project import current_folder, find_root
from projectfence.sessions.lookup import find_session, require_finished, session_dir
from projectfence.system.tracker import TRACKER


def _log(session_id: str, built: ChangeSet, environ: Mapping[str, str], err: TextIO) -> None:
    """A review is still useful when its log cannot be written: warn and go on."""
    try:
        with AuditLog.open(session_id, environ) as audit:
            audit.write("changes.summary", **built.counts())
    except OSError:
        err.write("warning: the review could not be written to the audit log\n")


def review(
    given: str | None, *, stat: bool, environ: Mapping[str, str], out: TextIO, err: TextIO
) -> ExitCode:
    record = find_session(environ, given, lambda: find_root(current_folder()))
    require_finished(record)
    TRACKER.session = record.id
    folder = session_dir(environ, record)
    built = change_set(folder, Path(record.project_root))
    diff = readable(folder, built)
    _log(record.id, built, environ, err)

    head = "\n".join(summary(record.id, record.project_root, built, diff)) + "\n"
    try:
        out.write(head)
        out.flush()
        if stat or not diff.lines:
            return ExitCode.OK
        body = "\n".join(diff_lines(diff, color=use_color(out, environ))) + "\n"
        if not (is_terminal(out) and show_in_pager(head + body, environ, err)):
            out.write(body)
            out.flush()
    except BrokenPipeError:  # "review | head": the reader has seen enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), out.fileno())  # for Python's last flush
    return ExitCode.OK


def run_review(args: argparse.Namespace) -> int:
    return review(args.id, stat=args.stat, environ=os.environ, out=sys.stdout, err=sys.stderr)


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "id", nargs="?", help="a session ID or the start of one (default: the newest ended session)"
    )
    parser.add_argument("--stat", action="store_true", help="show the summary without the diff")


REVIEW = Command(
    name="review",
    summary="show what a session changed",
    handler=run_review,
    configure=_configure,
)
