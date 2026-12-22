"""Recovery at the start of every command except ``check`` (SESSION_SPEC § 2, FR-SES-004, T4.4).

For each kept session:
- ``running`` with a dead owner is ``stale``: its sandbox is removed, and it becomes ``ended``.
  The workspace is always kept (N1).
- ``failed`` with a dead owner: its containers are removed, because the kill may have come during
  the teardown, then its folder (no agent work exists; owner decision 2026-12-19). With a live
  owner, that process is still cleaning up: it is left alone.
- ``creating`` or ``ready`` with a dead owner is treated as ``failed`` (owner decision
  2026-12-14): its containers are removed (Podman only for ``ready`` and ``failed``), then its
  folder.
- The gateway's socket folder of a killed session is removed with its sandbox (owner decision
  2026-12-19).
- ``applied`` or ``discarded`` with a dead owner: the session is done but its folder is still there;
  it is removed.
- ``applying`` with a dead owner is an interrupted apply: only reported. Nothing is restored
  without the user asking (FR-APP-007, T5.4).
- A record that cannot be read is reported and left as is. An empty folder is removed.

Each recovery is in the session's audit log, and so is each thing that could not be removed (T6.1).

Podman is used only for those sessions, never on every command (owner decision 2026-12-14).
A sandbox that cannot be removed is reported; the session stays ``stale`` for the next try.
"""

import contextlib
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field

from projectfence.audit import AuditLog, log_path
from projectfence.errors import Category, ProjectFenceError
from projectfence.gateway.server import remove_leftover
from projectfence.sandbox import podman
from projectfence.sessions import records
from projectfence.sessions.records import BadRecord, Record, State
from projectfence.workspace.copy import remove_session_folder

RemoveSandbox = Callable[[str, Mapping[str, str]], None]


def remove_sandbox(session_id: str, environ: Mapping[str, str]) -> None:
    """Remove the session's containers (agent first; missing is fine). Raises
    ``ProjectFenceError`` if one is left."""
    sandbox = podman.Sandbox.for_session(
        session_id, records.sessions_folder(environ) / session_id, environ
    )
    podman.stop(sandbox)


@dataclass
class Report:
    recovered: list[str] = field(default_factory=list)  # stale → ended
    cleaned: list[str] = field(default_factory=list)  # failed or stuck setup, removed
    unreadable: list[str] = field(default_factory=list)
    left: list[str] = field(default_factory=list)  # sandbox could not be removed
    interrupted: list[Record] = field(default_factory=list)  # an apply was cut short


def _alive(record: Record) -> bool:
    return records.owner_alive(record.owner)


class _Left(Exception):
    """Something could not be removed: a fixed name for it, and the type of the error."""

    def __init__(self, resource: str, error: str) -> None:
        super().__init__(resource)
        self.resource = resource
        self.error = error


@contextlib.contextmanager
def _removing(resource: str) -> Iterator[None]:
    try:
        yield
    except (ProjectFenceError, OSError) as exc:
        raise _Left(resource, type(exc).__name__) from None


def _clean_running(environ: Mapping[str, str], session_id: str, remove: RemoveSandbox) -> None:
    with _removing("sandbox"):
        remove(session_id, environ)
    with _removing("gateway folder"):
        remove_leftover(environ, session_id)


def _clean_setup(environ: Mapping[str, str], record: Record, remove: RemoveSandbox) -> None:
    if record.state in (State.READY, State.FAILED):
        with _removing("sandbox"):
            remove(record.id, environ)
    with _removing("gateway folder"):
        remove_leftover(environ, record.id)
    with _removing("session folder"):
        remove_session_folder(environ, record.id)


def _removed_empty(environ: Mapping[str, str], session_id: str) -> bool:
    """Remove a session folder with nothing in it: the last step of a removal that was killed.
    ``rmdir`` fails for anything else."""
    try:
        (records.sessions_folder(environ) / session_id).rmdir()
    except OSError:
        return False
    return True


def _log(environ: Mapping[str, str], session_id: str, event: str, **fields: object) -> None:
    """Note it in the session's audit log. A log that cannot be written stops nothing: the
    recovery goes on, and the terminal message still comes (owner decision 2026-12-19)."""
    with contextlib.suppress(ProjectFenceError, OSError), AuditLog.open(session_id, environ) as log:
        log.write(event, **fields)


def recover(environ: Mapping[str, str], *, remove: RemoveSandbox | None = None) -> Report:
    remove = remove or remove_sandbox
    report = Report()
    for session_id in records.session_ids(environ):
        try:
            record = records.read(environ, session_id)
        except BadRecord:
            if not _removed_empty(environ, session_id):
                report.unreadable.append(session_id)
            continue
        try:
            setup = record.state in (State.CREATING, State.READY, State.FAILED)
            if setup and not _alive(record):
                _clean_setup(environ, record, remove)
                if record.state is not State.FAILED and log_path(session_id, environ).exists():
                    _log(environ, session_id, "session.recovered")  # killed before it could say so
                report.cleaned.append(session_id)
            elif record.state is State.APPLYING and not _alive(record):
                report.interrupted.append(record)
            elif record.state in (State.APPLIED, State.DISCARDED) and not _alive(record):
                with _removing("session folder"):
                    remove_session_folder(environ, session_id)
                report.cleaned.append(session_id)
            elif record.state is State.RUNNING and not _alive(record):
                record = record.moved_to(State.STALE)
                records.write(environ, record)
                _clean_running(environ, session_id, remove)
                records.write(environ, record.moved_to(State.ENDED))
                _log(environ, session_id, "session.recovered")
                report.recovered.append(session_id)
            elif record.state is State.STALE:  # an earlier removal failed: try again
                _clean_running(environ, session_id, remove)
                records.write(environ, record.moved_to(State.ENDED))
                _log(environ, session_id, "session.recovered")
                report.recovered.append(session_id)
        except _Left as left:
            _log(environ, session_id, "cleanup.failed", resource=left.resource, error=left.error)
            report.left.append(session_id)
        except (ProjectFenceError, OSError):
            report.left.append(session_id)
    return report


def interrupted_applies(environ: Mapping[str, str], project_root: str) -> list[Record]:
    """The sessions of this project whose apply was cut short, newest first. Call it with the
    project's lock held, or check the owner: a running apply looks the same."""
    found = []
    for session_id in records.session_ids(environ):
        with contextlib.suppress(BadRecord):
            record = records.read(environ, session_id)
            if record.state is State.APPLYING and record.project_root == project_root:
                found.append(record)
    return sorted(found, key=lambda record: record.created, reverse=True)


def refuse_interrupted(environ: Mapping[str, str], project_root: str) -> None:
    """``run`` may not copy a half-changed project (exit 7, owner decision 2026-12-19)."""
    for record in interrupted_applies(environ, project_root):
        raise ProjectFenceError(
            f"the apply of session {record.id} was interrupted, so this project may be"
            " half-changed",
            f"put it back with 'projectfence apply {record.id} --restore', then run again",
            Category.REFUSED,
        )


def messages(report: Report) -> list[str]:
    """The lines the CLI prints on stderr (owner decision 2026-12-14)."""
    lines = []
    for session_id in report.recovered:
        lines.append(
            f"recovered session {session_id}: ProjectFence was stopped; its sandbox was removed"
        )
        lines.append(f"  the workspace is kept: review it with 'projectfence review {session_id}'")
    for session_id in report.left:
        lines.append(
            f"warning: session {session_id}: its leftovers could not be removed; "
            "the next command tries again"
        )
    for record in report.interrupted:
        lines.append(
            f"warning: the apply of session {record.id} was interrupted; "
            f"{record.project_root} may be half-changed"
        )
        lines.append(f"  put it back with 'projectfence apply {record.id} --restore'")
    for session_id in report.unreadable:
        lines.append(f"warning: session {session_id}: its record cannot be read; left as is")
    return lines
