"""The running session of a project, seen from a second terminal (F-17, CLI_SPEC § 3.10, T7.4).

It only reads: the session record, the audit log, ProjectFence's baseline and the workspace. It
takes no lock and starts no recovery, so it can never get in the way of ``run``.
"""

import json
import os
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.audit import log_path
from projectfence.errors import Category, ProjectFenceError
from projectfence.gateway.server import MAX_BLOCKED_HOSTS
from projectfence.sessions import network, records
from projectfence.sessions.listing import kept_sessions
from projectfence.sessions.records import BadRecord, Record, State
from projectfence.system.files import open_regular
from projectfence.workspace.live import LiveTree, Look

CHUNK = 1024 * 1024
_STARTING = (State.CREATING, State.READY)


@dataclass(frozen=True)
class Snapshot:
    record: Record
    look: Look
    blocked: network.Blocked
    running: bool


def _is_running(record: Record) -> bool:
    return record.state is State.RUNNING and records.owner_alive(record.owner)


def find_running(environ: Mapping[str, str], root: Path) -> Record:
    """The project's running session. Exit 4 if there is none."""
    starting = None
    for item in kept_sessions(environ, root):
        if _is_running(item.record):
            return item.record
        if item.record.state in _STARTING and records.owner_alive(item.record.owner):
            starting = item.record
    if starting is not None:
        raise ProjectFenceError(
            f"session {starting.id} is still starting",
            "run 'projectfence status' again in a moment",
            Category.PROJECT,
        )
    raise ProjectFenceError(
        "no running session for this project",
        "start one with 'projectfence run', or see the kept ones with 'projectfence list'",
        Category.PROJECT,
    )


class BlockedLog:
    """Counts the blocked attempts in a session's audit log. Each call reads only what is new."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._at = 0
        self._rest = b""
        self._counts: Counter[str] = Counter()
        self._other = 0

    def read(self) -> network.Blocked:
        """Raises ``OSError`` if the log cannot be read."""
        fd = open_regular(self._path.parent, self._path.name)
        try:
            os.lseek(fd, self._at, os.SEEK_SET)
            while chunk := os.read(fd, CHUNK):
                self._at += len(chunk)
                *lines, self._rest = (self._rest + chunk).split(b"\n")
                for line in lines:
                    self._count(line)
        finally:
            os.close(fd)
        return network.summarize(self._counts, self._other)

    def _count(self, line: bytes) -> None:
        try:
            event = json.loads(line)
        except ValueError:
            return
        if not isinstance(event, dict) or event.get("event") != "net.block":
            return
        host = str(event.get("host") or event.get("ip") or "")
        if host in self._counts or len(self._counts) < MAX_BLOCKED_HOSTS:  # as the gateway does
            self._counts[host] += 1
        else:
            self._other += 1


class Watcher:
    """Takes snapshots of one session."""

    def __init__(self, environ: Mapping[str, str], record: Record) -> None:
        self._environ = environ
        self._record = record
        self._tree = LiveTree(Path(records.sessions_folder(environ)) / record.id)
        self._log = BlockedLog(log_path(record.id, environ))

    def snapshot(self) -> Snapshot | None:
        """``None`` if the session's folder is gone: it was applied or discarded meanwhile."""
        try:
            self._record = records.read(self._environ, self._record.id)
            look = self._tree.look()
        except (BadRecord, OSError):
            return None
        try:
            blocked = self._log.read()
        except OSError as exc:
            raise ProjectFenceError(
                f"the log of session {self._record.id} cannot be read"
                f" ({exc.strerror or 'unknown reason'})",
                f"check {log_path(self._record.id, self._environ)}",
                Category.ENVIRONMENT,
            ) from None
        return Snapshot(self._record, look, blocked, _is_running(self._record))
