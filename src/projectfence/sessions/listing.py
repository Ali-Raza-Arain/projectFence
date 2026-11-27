"""The kept sessions, newest first (CLI_SPEC § 3.4, FR-SES-006, T4.6).

Reads the session records only: no workspace is opened and Podman is not called. A record that
cannot be read is left out here, because recovery has already reported it on stderr.
"""

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.sessions import records
from projectfence.sessions.records import BadRecord, Record


@dataclass(frozen=True)
class Listed:
    record: Record
    project_missing: bool


def _is_missing(project_root: str) -> bool:
    """The project's folder is gone. A folder that merely cannot be reached is not "missing"."""
    try:
        return not stat.S_ISDIR(os.stat(project_root).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False


def kept_sessions(environ: Mapping[str, str], project_root: Path | None = None) -> list[Listed]:
    """The kept sessions of ``project_root`` (its real path), or of every project if ``None``."""
    try:
        session_ids = records.session_ids(environ)
    except OSError as exc:
        raise ProjectFenceError(
            f"the sessions folder cannot be read ({exc.strerror or 'unknown reason'})",
            f"check the permissions of {records.sessions_folder(environ)}",
            Category.ENVIRONMENT,
        ) from None
    found = []
    for session_id in session_ids:
        try:
            record = records.read(environ, session_id)
        except BadRecord:
            continue
        if project_root is None or record.project_root == str(project_root):
            found.append(Listed(record, _is_missing(record.project_root)))
    # RFC 3339 in UTC sorts as text; the ID keeps the order stable within one second.
    return sorted(found, key=lambda item: (item.record.created, item.record.id), reverse=True)
