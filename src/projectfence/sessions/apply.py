"""Applying a session to its project, and undoing an interrupted apply (ARCHITECTURE § 8 steps 5
to 9, SESSION_SPEC § 2, T5.4). The CLI shows and asks; this module locks, records and writes.

Order, so that a kill at any moment can be repaired:
1. the backup and the journal are on disk;
2. the record says ``applying``, with this process as the owner;
3. the project is written;
4. the record says ``applied``;
5. the session folder is removed, with the workspace, the backup and the journal.

A kill before 2 has changed nothing. Between 2 and 4 the next command names ``apply --restore``.
After 4 the next command removes the folder (``recovery``).

A failure restores the project at once. A signal does not: the journal stays, and the user decides
(CLI_SPEC § 3.6).
"""

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from projectfence import apply as applying
from projectfence.apply import Journal
from projectfence.audit import AuditLog
from projectfence.changes import ChangeSet
from projectfence.errors import Category, Interrupted, ProjectFenceError
from projectfence.policy.approval import project_id
from projectfence.sessions import lock, records
from projectfence.sessions.lookup import session_dir
from projectfence.sessions.records import BadRecord, Record, State
from projectfence.workspace import Fingerprint
from projectfence.workspace.copy import remove_session_folder


@dataclass(frozen=True)
class Opened:
    """A session whose project is there and locked."""

    record: Record
    root: Path
    folder: Path


def open_session(environ: Mapping[str, str], record: Record) -> Opened:
    """``lock_session``, for a project that must be there (exit 4)."""
    root = Path(record.project_root)
    if root.is_symlink() or not root.is_dir():
        raise ProjectFenceError(
            f"the project of session {record.id} is missing: {root}",
            "put the project folder back in its place, then try again",
            Category.PROJECT,
        )
    return lock_session(environ, record)


def lock_session(environ: Mapping[str, str], record: Record) -> Opened:
    """Lock the project of ``record`` (exit 7 if a session or an apply runs there), then read the
    record again: it may have changed before the lock was taken."""
    root = Path(record.project_root)
    lock.acquire(environ, project_id(root))
    try:
        record = records.read(environ, record.id)
    except BadRecord:
        raise ProjectFenceError(
            f"session {record.id} is gone, or its record cannot be read",
            "run 'projectfence list --all' to see the kept sessions",
            Category.PROJECT,
        ) from None
    return Opened(record, root, session_dir(environ, record))


def restore_command(session_id: str) -> str:
    return f"projectfence apply {session_id} --restore"


def _reason(exc: Exception) -> str:
    """Why a write failed, without any path: an ``OSError`` names files in its own text."""
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return "unexpected error"


def _stale(path: str) -> ProjectFenceError:
    return ProjectFenceError(
        f"{path} changed while the changes were being applied; nothing of this session is applied",
        "run the same command again to see what no longer fits",
        Category.REFUSED,
    )


def _not_written(reason: str, state: str) -> ProjectFenceError:
    return ProjectFenceError(
        f"the changes could not be applied ({reason}); {state}",
        "check the free disk space and the permissions of the project folder, then try again",
        Category.ENVIRONMENT,
    )


def execute(
    environ: Mapping[str, str],
    opened: Opened,
    built: ChangeSet,
    copied: Mapping[str, Fingerprint],
    audit: AuditLog,
) -> None:
    """Write ``built``, which has just passed every check, to the project. On return the record is
    ``applied``. Any failure leaves the project as it was, or says exactly what to do."""
    try:
        journal = applying.prepare(opened.root, opened.folder, built, copied)
    except applying.Stale as exc:
        raise _stale(exc.path) from None
    except OSError as exc:
        raise _not_written(_reason(exc), "the project is unchanged") from None

    record = replace(opened.record.moved_to(State.APPLYING), owner=records.current_owner())
    writer = applying.Writer(opened.root, opened.folder, built, journal)
    try:
        records.write(environ, record)
        writer.write()
        records.write(environ, record.moved_to(State.APPLIED))
    except Interrupted:
        raise
    except Exception as exc:
        _undo(environ, replace(opened, record=record), journal, writer, audit, exc)
        if isinstance(exc, applying.Stale):
            raise _stale(exc.path) from None
        if isinstance(exc, OSError):
            raise _not_written(_reason(exc), "the project is as it was before") from None
        raise
    log(audit, "apply.done", files=len(built.changes))


def _undo(
    environ: Mapping[str, str],
    opened: Opened,
    journal: Journal,
    writer: "applying.Writer",
    audit: AuditLog,
    cause: Exception,
) -> None:
    """Restore after a failure. An edit someone made to a file the apply had already written is not
    overwritten here: ``--restore`` asks first."""
    record = opened.record
    try:
        if applying.edited(opened.root, journal, writer.touched):
            raise OSError
        applying.restore(opened.root, opened.folder, journal, writer.touched)
        records.write(environ, record.moved_to(State.ENDED))
    except Interrupted:
        raise
    except Exception:
        raise ProjectFenceError(
            f"the changes could not be applied ({_reason(cause)}), and the project could not be"
            " put back completely; the backup is kept",
            f"check the free disk space and the permissions of the project folder, then run"
            f" '{restore_command(record.id)}'",
            Category.ENVIRONMENT,
        ) from None
    _drop_backup(opened.folder)
    why = "stale" if isinstance(cause, applying.Stale) else "write_failed"
    log(audit, "apply.restored", files=len(writer.touched), cause=why)


def _drop_backup(folder: Path) -> None:
    """The project is restored and the record says so: a leftover backup is only garbage, which
    the next apply or the removal of the session takes away."""
    with contextlib.suppress(OSError):
        applying.remove(folder)


def log(audit: AuditLog | None, event: str, **fields: object) -> None:
    """Log an outcome. The project is already written or restored: a full disk must not turn that
    into a failure."""
    if audit is not None:
        with contextlib.suppress(OSError):
            audit.write(event, **fields)


def finish(environ: Mapping[str, str], record: Record, audit: AuditLog) -> None:
    """Remove the applied session's folder (D25). Exit 8 if something is left."""
    try:
        remove_session_folder(environ, record.id)
    except OSError as exc:
        log(audit, "cleanup.failed", resource="workspace", error=type(exc).__name__)
        raise ProjectFenceError(
            f"the changes are applied, but the workspace could not be removed"
            f" ({_reason(exc)}): {session_dir(environ, record)}",
            "the next command tries again; or delete that folder by hand",
            Category.CLEANUP,
        ) from None


def read_journal(opened: Opened) -> Journal:
    try:
        return applying.read(opened.folder)
    except applying.BadJournal:
        raise ProjectFenceError(
            f"the journal of the interrupted apply of session {opened.record.id} cannot be read",
            f"restore the project by hand: the old files are in {opened.folder / 'apply'}",
            Category.ENVIRONMENT,
        ) from None


def edited(opened: Opened, journal: Journal) -> tuple[str, ...]:
    try:
        return applying.edited(opened.root, journal)
    except OSError as exc:
        raise _not_restored(opened, _reason(exc)) from None


def undo_interrupted(
    environ: Mapping[str, str], opened: Opened, journal: Journal, audit: AuditLog | None
) -> None:
    """``--restore``: bring back every file the apply touched. The session is ``ended`` again."""
    try:
        applying.restore(opened.root, opened.folder, journal)
        records.write(environ, opened.record.moved_to(State.ENDED))
    except applying.Stale as exc:
        raise _not_restored(opened, f"{exc.path} is in the way") from None
    except OSError as exc:
        raise _not_restored(opened, _reason(exc)) from None
    _drop_backup(opened.folder)
    log(audit, "apply.restored", files=len(journal.items), cause="interrupted")


def _not_restored(opened: Opened, reason: str) -> ProjectFenceError:
    return ProjectFenceError(
        f"the project could not be put back completely ({reason}); the backup is kept",
        "check the free disk space and the project folder, then run"
        f" '{restore_command(opened.record.id)}' again",
        Category.ENVIRONMENT,
    )
