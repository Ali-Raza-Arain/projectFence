"""``projectfence discard [id] [--yes]`` (CLI_SPEC § 3.7; FR-DIS-001 to 003, T5.5).

The project is never written. The count in the question is fresh, so it is also right for a session
that was cut short; a count that fails stops nothing (owner decisions 2026-12-20).
"""

import argparse
import os
import sys
from collections.abc import Mapping
from typing import TextIO

from projectfence.audit import AuditLog, log_path
from projectfence.changes import ChangeSet, change_set
from projectfence.cli.changes_output import plural
from projectfence.cli.registry import Command
from projectfence.cli.terminal import confirm
from projectfence.cli.text import one_line
from projectfence.errors import ExitCode, Interrupted, ProjectFenceError
from projectfence.project import current_folder, find_root
from projectfence.sessions import discard as session_discard
from projectfence.sessions.apply import Opened, lock_session
from projectfence.sessions.lookup import find_session, require_finished


def _count(opened: Opened) -> ChangeSet | None:
    try:
        return change_set(opened.folder, opened.root)
    except Interrupted:
        raise
    except (ProjectFenceError, OSError):
        return None


def _question(session_id: str, built: ChangeSet | None) -> tuple[str, list[str]]:
    """The question, and a line about work that is not in the count."""
    if built is None:
        return (
            f"Delete session {session_id} and its unapplied changes (they could not be counted)?",
            [],
        )
    counted = {change.path for change in built.changes}
    others = sum(1 for item in built.refusals if item.path and item.path not in counted)
    details = [f"also deleted: {plural(others, 'item')} that apply would refuse"] if others else []
    changes = plural(len(built.changes), "unapplied change")
    return f"Delete session {session_id} and its {changes}?", details


def discard(
    given: str | None,
    *,
    assume_yes: bool,
    environ: Mapping[str, str],
    stdin: TextIO,
    out: TextIO,
    err: TextIO,
) -> ExitCode:
    record = find_session(environ, given, lambda: find_root(current_folder()))
    require_finished(record)
    session_discard.require_no_backup(record)
    opened = lock_session(environ, record)
    record = opened.record
    require_finished(record)
    session_discard.require_no_backup(record)

    if not assume_yes:
        question, details = _question(record.id, _count(opened))
        if not confirm(question, yes_flag="--yes", stdin=stdin, stderr=err, details=details):
            err.write("nothing was deleted\n")
            return ExitCode.OK

    audit: AuditLog | None = None
    try:
        audit = AuditLog.open(record.id, environ)
    except OSError:  # a full disk must not stop what frees it (owner decision 2026-12-20)
        err.write("warning: the discard could not be written to the audit log\n")
    try:
        session_discard.execute(environ, opened, audit)
    finally:
        if audit is not None:
            audit.close()
    out.write(f"session {record.id} was deleted\n")
    if audit is not None:
        out.write(f"its log is kept: {one_line(str(log_path(record.id, environ)))}\n")
    return ExitCode.OK


def run_discard(args: argparse.Namespace) -> int:
    return discard(
        args.id,
        assume_yes=args.yes,
        environ=os.environ,
        stdin=sys.stdin,
        out=sys.stdout,
        err=sys.stderr,
    )


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "id", nargs="?", help="a session ID or the start of one (default: the newest ended session)"
    )
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")


DISCARD = Command(
    name="discard",
    summary="delete a session and its unapplied changes",
    handler=run_discard,
    configure=_configure,
)
