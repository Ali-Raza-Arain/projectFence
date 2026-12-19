"""Deleting a session without applying it (SESSION_SPEC § 2, FR-DIS-002, FR-DIS-003, T5.5).

The record says ``discarded`` before anything is deleted, so a half-deleted workspace can never be
reviewed or applied, and the next command finishes the deletion (``recovery``).
"""

import contextlib
from collections.abc import Mapping
from dataclasses import replace

from projectfence.audit import AuditLog
from projectfence.errors import Category, ProjectFenceError
from projectfence.sessions import records
from projectfence.sessions.apply import Opened, log, restore_command
from projectfence.sessions.listing import is_missing
from projectfence.sessions.records import Record, State
from projectfence.workspace.copy import remove_session_folder


def require_no_backup(record: Record) -> None:
    """Refuse (exit 7) a session that holds the only backup of a half-changed project. Without the
    project, there is nothing left to put back."""
    if record.state is State.APPLYING and not is_missing(record.project_root):
        raise ProjectFenceError(
            f"the apply of session {record.id} was interrupted, and this session holds the backup"
            " of the project",
            f"put the project back first with '{restore_command(record.id)}'",
            Category.REFUSED,
        )


def execute(environ: Mapping[str, str], opened: Opened, audit: AuditLog | None) -> None:
    """Delete the session folder, following no link. Exit 8 if something is left."""
    record, folder = opened.record, opened.folder
    gone = replace(record.moved_to(State.DISCARDED), owner=records.current_owner())
    try:
        records.write(environ, gone)
    except OSError:  # a full disk: without a record, the session cannot be used either
        with contextlib.suppress(OSError):
            (folder / records.RECORD).unlink()
    try:
        remove_session_folder(environ, record.id)
    except OSError as exc:
        log(audit, "cleanup.failed", resource="session folder", error=type(exc).__name__)
        raise ProjectFenceError(
            f"session {record.id} could not be deleted completely"
            f" ({exc.strerror or 'unknown reason'}); what is left is in {folder}",
            "the next command tries again; or delete that folder by hand",
            Category.CLEANUP,
        ) from None
    log(audit, "discard.done")
