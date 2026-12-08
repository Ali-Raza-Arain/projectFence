"""Find the session a command means (CLI_SPEC § 1 "Session argument", D33). Shared by ``review``,
``apply`` and ``discard`` (T5.2)."""

import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.sessions import records
from projectfence.sessions.listing import kept_sessions
from projectfence.sessions.records import BadRecord, Record, State

_PREFIX = re.compile(r"[a-z0-9]{1,6}")
_LIST = "run 'projectfence list --all' to see the kept sessions"
_BUSY = {
    State.CREATING: "is still starting",
    State.READY: "is still starting",
    State.RUNNING: "is still running",
    State.STALE: "was cut short and its sandbox is not removed yet",
}


def _none(message: str, fix: str = _LIST) -> ProjectFenceError:
    return ProjectFenceError(message, fix, Category.PROJECT)


def find_session(
    environ: Mapping[str, str], given: str | None, project: Callable[[], Path]
) -> Record:
    """The session with ID (or unique prefix) ``given``. Without one, the newest ``ended`` session
    of ``project()``, which is called only then. Exit 4 if there is none."""
    if given is None:
        for item in kept_sessions(environ, project()):
            if item.record.state is State.ENDED:
                return item.record
        raise _none("there is no ended session for this project")
    if not _PREFIX.fullmatch(given):
        raise _none(f"'{given}' is not a session ID")
    try:
        found = [item for item in records.session_ids(environ) if item.startswith(given)]
    except OSError:
        raise _none(
            "the sessions folder cannot be read",
            f"check the permissions of {records.sessions_folder(environ)}",
        ) from None
    if not found:
        raise _none(f"there is no session '{given}'")
    if len(found) > 1:
        raise _none(
            f"'{given}' matches {len(found)} sessions", "give more characters of the session ID"
        )
    try:
        record = records.read(environ, found[0])
    except BadRecord:
        raise _none(
            f"the record of session {found[0]} cannot be read",
            f"its files are in {records.sessions_folder(environ) / found[0]}",
        ) from None
    if record.state in (State.FAILED, State.APPLIED, State.DISCARDED):
        raise _none(f"session {record.id} has no workspace any more")
    return record


def require_finished(record: Record) -> None:
    """Refuse (exit 7) a session whose sandbox may still be there."""
    if record.state in _BUSY:
        raise ProjectFenceError(
            f"session {record.id} {_BUSY[record.state]}",
            "end the session first, then run this command again",
            Category.REFUSED,
        )


def session_dir(environ: Mapping[str, str], record: Record) -> Path:
    return Path(os.path.join(records.sessions_folder(environ), record.id))
