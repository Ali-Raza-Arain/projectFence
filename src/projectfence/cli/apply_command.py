"""``projectfence apply [id] [--restore]`` (CLI_SPEC § 3.6, ARCHITECTURE § 8, T5.4).

``apply`` always asks a human (FR-APP-001, D39): ``confirm`` is never given ``assume_yes``, there is
no ``--yes``, and stdin, stdout and stderr must all be terminals, so the summary is seen before the
answer.
"""

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TextIO

from projectfence.apply import Journal, Problem, changed_elsewhere, load_fingerprints, problems
from projectfence.audit import AuditLog
from projectfence.changes import ChangeSet, change_set, readable, recheck
from projectfence.cli.changes_output import ignored_lines, plural, summary
from projectfence.cli.registry import Command
from projectfence.cli.terminal import confirm, is_terminal
from projectfence.cli.text import one_line
from projectfence.errors import Category, ExitCode, Interrupted, ProjectFenceError
from projectfence.project import current_folder, find_root
from projectfence.sessions import apply as session_apply
from projectfence.sessions import records
from projectfence.sessions.apply import Opened
from projectfence.sessions.lookup import find_session, require_finished
from projectfence.sessions.records import BadRecord, Record, State
from projectfence.sessions.recovery import interrupted_applies

MAX_ELSEWHERE = 20
COMMIT_HINT = "Changes are uncommitted. Check them with git diff, then commit."


def _open_log(session_id: str, environ: Mapping[str, str]) -> AuditLog:
    """Nothing is applied without a record (owner decision 2026-12-20)."""
    try:
        return AuditLog.open(session_id, environ)
    except OSError:
        raise ProjectFenceError(
            "the audit log cannot be written, so nothing was applied",
            "check the free disk space and the permissions of ProjectFence's state folder",
            Category.ENVIRONMENT,
        ) from None


def _refuse(session_id: str, found: Sequence[Problem], audit: AuditLog, err: TextIO) -> None:
    """Name every file and reason, then exit 7 (FR-APP-010)."""
    if not found:
        return
    reasons = [{"path": item.path, "reason": item.code} for item in found]
    session_apply.log(audit, "apply.refused", reasons=reasons)
    for item in found:
        where = f"{one_line(item.path)}: " if item.path else ""
        err.write(f"refused: {where}{item.reason.value}\n")
    raise ProjectFenceError(
        f"session {session_id} cannot be applied: {plural(len(found), 'problem')}."
        " The project is unchanged and the workspace is kept",
        f"see the changes with 'projectfence review {session_id}', or start a new session",
        Category.REFUSED,
    )


def _need_terminals(streams: Sequence[TextIO | None]) -> None:
    if not all(stream is not None and is_terminal(stream) for stream in streams):
        raise ProjectFenceError(
            "apply shows the changes and asks before it writes, so it needs a terminal",
            "run it in a terminal, without redirecting its input or output",
            Category.USAGE,
        )


def _elsewhere_lines(paths: Sequence[str]) -> list[str]:
    if not paths:
        return []
    lines = [
        "",
        f"warning: {plural(len(paths), 'other project file')} changed since the session started"
        " (apply does not touch them):",
        *(f"  {one_line(path)}" for path in paths[:MAX_ELSEWHERE]),
    ]
    if len(paths) > MAX_ELSEWHERE:
        lines.append(f"  +{len(paths) - MAX_ELSEWHERE} more")
    return lines


def _applied_lines(built: ChangeSet, root: Path) -> list[str]:
    lines = [f"applied {plural(len(built.changes), 'changed file')} to {one_line(str(root))}:"]
    for change in built.changes:
        name = one_line(change.path)
        if change.old_path is not None:
            name = f"{one_line(change.old_path)} => {name}"
        lines.append(f"  {change.kind.value:<7}  {name}")
    return [*lines, COMMIT_HINT]


def _write(stream: TextIO, lines: Sequence[str]) -> None:
    stream.write("\n".join(lines) + "\n")
    stream.flush()


def _say_where_it_stands(opened: Opened, environ: Mapping[str, str], err: TextIO) -> None:
    """After a signal: is the project half-changed, and how to put it back."""
    try:
        state = records.read(environ, opened.record.id).state
    except BadRecord:
        return
    if state is State.APPLYING:
        command = session_apply.restore_command(opened.record.id)
        err.write(
            "warning: the apply was interrupted; the project may be half-changed\n"
            f"  put it back with '{command}'\n"
        )
    elif state is State.APPLIED:
        err.write("the changes were applied before the interruption\n")


def apply(
    given: str | None,
    *,
    environ: Mapping[str, str],
    stdin: TextIO,
    out: TextIO,
    err: TextIO,
) -> ExitCode:
    record = find_session(environ, given, lambda: find_root(current_folder()))
    require_finished(record)
    opened = session_apply.open_session(environ, record)
    record, root = opened.record, opened.root
    require_finished(record)
    if record.state is not State.ENDED:
        raise ProjectFenceError(
            f"an earlier apply of session {record.id} was interrupted",
            f"put the project back first with '{session_apply.restore_command(record.id)}'",
            Category.REFUSED,
        )

    built = change_set(opened.folder, root)
    if not built.changes and not built.refusals:
        _write(
            err,
            [
                f"session {record.id} changed nothing, so there is nothing to apply",
                *ignored_lines(built),
                f"the session is kept; remove it with 'projectfence discard {record.id}'",
            ],
        )
        return ExitCode.OK

    with _open_log(record.id, environ) as audit:
        loaded = load_fingerprints(opened.folder)
        _refuse(record.id, problems(root, loaded, built), audit, err)
        copied = loaded or {}  # never missing here: that is a problem, refused above
        _need_terminals((stdin, out, err))
        lines = summary(record.id, record.project_root, built, readable(opened.folder, built))
        _write(out, [*lines, *_elsewhere_lines(changed_elsewhere(root, copied, built)), ""])
        question = f"Apply {plural(len(built.changes), 'changed file')} to {root}?"
        if not confirm(question, stdin=stdin, stderr=err):
            _write(err, ["nothing was applied; the session is kept"])
            return ExitCode.OK

        # The project or its policy may have changed while the question waited.
        built = recheck(opened.folder, root, built)
        _refuse(record.id, problems(root, copied, built), audit, err)
        try:
            session_apply.execute(environ, opened, built, copied, audit)
        except Interrupted:
            _say_where_it_stands(opened, environ, err)
            raise
        _write(out, _applied_lines(built, root))
        session_apply.finish(environ, record, audit)
    return ExitCode.OK


def _find_interrupted(environ: Mapping[str, str], given: str | None) -> Record | None:
    if given is None:
        found = interrupted_applies(environ, str(find_root(current_folder())))
        return found[0] if found else None
    record = find_session(environ, given, lambda: find_root(current_folder()))
    require_finished(record)
    return record if record.state is State.APPLYING else None


def _may_overwrite(changed: Sequence[str], journal: Journal, stdin: TextIO, err: TextIO) -> bool:
    """Ask before work that was done after the crash is lost. A file at a path that was free before
    the apply is deleted, not overwritten, so say that (owner decision 2026-12-20)."""
    was_free = {item.path for item in journal.items if item.old.kind in ("absent", "folder")}
    note = " (will be deleted: it was not there before the apply)"
    action = "Overwrite or delete" if was_free & set(changed) else "Overwrite"
    return confirm(
        f"{action} {plural(len(changed), 'edited file')} to put the project back?",
        stdin=stdin,
        stderr=err,
        details=[
            "edited after the apply stopped:",
            *(f"  {path}{note if path in was_free else ''}" for path in changed),
        ],
    )


def restore(
    given: str | None, *, environ: Mapping[str, str], stdin: TextIO, err: TextIO
) -> ExitCode:
    record = _find_interrupted(environ, given)
    opened = None if record is None else session_apply.open_session(environ, record)
    if opened is None or opened.record.state is not State.APPLYING:
        _write(err, ["nothing to restore: no apply was interrupted"])
        return ExitCode.OK
    record = opened.record
    journal = session_apply.read_journal(opened)
    changed = session_apply.edited(opened, journal)
    if changed and not _may_overwrite(changed, journal, stdin, err):
        _write(err, ["nothing was restored; the backup is kept"])
        return ExitCode.OK

    audit: AuditLog | None = None
    try:
        audit = AuditLog.open(record.id, environ)
    except OSError:  # saving the project matters more than the log (owner decision 2026-12-20)
        err.write("warning: the restore could not be written to the audit log\n")
    try:
        session_apply.undo_interrupted(environ, opened, journal, audit)
    except Interrupted:
        _say_where_it_stands(opened, environ, err)
        raise
    finally:
        if audit is not None:
            audit.close()
    _write(
        err,
        [
            f"{one_line(str(opened.root))} is as it was before the apply",
            f"the session is kept: review it with 'projectfence review {record.id}'",
        ],
    )
    return ExitCode.OK


def run_apply(args: argparse.Namespace) -> int:
    if args.restore:
        return restore(args.id, environ=os.environ, stdin=sys.stdin, err=sys.stderr)
    return apply(args.id, environ=os.environ, stdin=sys.stdin, out=sys.stdout, err=sys.stderr)


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "id", nargs="?", help="a session ID or the start of one (default: the newest ended session)"
    )
    parser.add_argument(
        "--restore",
        action="store_true",
        help="put the project back after an interrupted apply",
    )


APPLY = Command(
    name="apply",
    summary="apply a session's changes to the project, after you approve them",
    handler=run_apply,
    configure=_configure,
)
