"""Session IDs, ``session.json`` and the session states (SESSION_SPEC § 1 and § 2, T4.4).

- An ID is six lowercase letters and digits, random, and unused among kept sessions.
- ``session.json`` (0600) is written atomically: a reader sees the old record or the new one.
- The owner is the ProjectFence process that runs the session: its PID *and* its start time
  (field 22 of ``/proc/<pid>/stat``), so a reused PID never looks like the owner (owner
  decision 2026-12-14).
- A state change must follow the table of SESSION_SPEC § 2; anything else is a bug (ValueError).
- The record is internal. A record that cannot be read is reported, never deleted.
"""

import enum
import json
import os
import re
import secrets
import string
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from projectfence.system import files, xdg

SESSIONS = "sessions"
RECORD = "session.json"
SESSION_ID = re.compile(r"[a-z0-9]{6}")
_ALPHABET = string.ascii_lowercase + string.digits
FORMAT = 1


class State(enum.Enum):
    CREATING = "creating"
    FAILED = "failed"
    READY = "ready"
    RUNNING = "running"
    STALE = "stale"
    ENDED = "ended"
    APPLYING = "applying"
    APPLIED = "applied"
    DISCARDED = "discarded"


NEXT: Mapping[State, frozenset[State]] = {
    State.CREATING: frozenset({State.READY, State.FAILED}),
    State.READY: frozenset({State.RUNNING, State.FAILED}),
    State.RUNNING: frozenset({State.ENDED, State.STALE}),
    State.STALE: frozenset({State.ENDED}),
    State.ENDED: frozenset({State.APPLYING, State.DISCARDED}),
    State.APPLYING: frozenset({State.APPLIED, State.ENDED, State.DISCARDED}),
    State.FAILED: frozenset(),
    State.APPLIED: frozenset(),
    State.DISCARDED: frozenset(),
}


class BadRecord(Exception):
    """``session.json`` is missing, unreadable or not a record of this format."""


@dataclass(frozen=True)
class Owner:
    pid: int
    start: int  # clock ticks after boot, from /proc/<pid>/stat


@dataclass(frozen=True)
class Record:
    id: str
    project_root: str
    created: str
    state: State
    owner: Owner
    ended: str | None = None
    runtime: str = "podman"  # the runtime handle is the session ID (T4.1)
    changed_files: int | None = None
    claude_version: str | None = None

    def moved_to(self, state: State, *, now: datetime | None = None) -> "Record":
        """This record in ``state``; ``ended`` is set when the session ends."""
        if state not in NEXT[self.state]:
            raise ValueError(f"no state change from {self.state.value} to {state.value}")
        ended = self.ended
        if state in (State.ENDED, State.FAILED) and ended is None:
            ended = timestamp(now)
        return replace(self, state=state, ended=ended)


def timestamp(now: datetime | None = None) -> str:
    """UTC, RFC 3339, whole seconds."""
    moment = (now or datetime.now(UTC)).astimezone(UTC).replace(microsecond=0)
    return moment.isoformat().replace("+00:00", "Z")


def parse_timestamp(text: str) -> datetime:
    """The moment written by ``timestamp``; ``ValueError`` for anything else."""
    moment = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if timestamp(moment) != text:  # strptime also takes "2026-1-2", which would sort wrongly
        raise ValueError("not a timestamp of a session record")
    return moment


def process_start(pid: int) -> int | None:
    """Field 22 of ``/proc/<pid>/stat`` (start time), or ``None`` if there is no such process.
    The command name (field 2) can hold spaces and ')', so parsing starts after the last ')'."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    fields = data[data.rfind(b")") + 2 :].split()
    try:
        return int(fields[19])  # field 22 overall; fields[0] is field 3
    except (IndexError, ValueError):
        return None


def current_owner() -> Owner:
    pid = os.getpid()
    start = process_start(pid)
    if start is None:  # pragma: no cover - /proc is always there on Linux
        raise OSError("cannot read this process's start time")
    return Owner(pid, start)


def owner_alive(owner: Owner) -> bool:
    return owner.pid > 0 and process_start(owner.pid) == owner.start


def sessions_folder(environ: Mapping[str, str]) -> Path:
    return xdg.data_home(environ) / xdg.APP / SESSIONS


def new_id(environ: Mapping[str, str]) -> str:
    """A random ID not used by a kept session. The folder itself is made with ``O_EXCL``-like
    ``mkdir`` later, so a race between two commands still cannot share an ID."""
    folder = sessions_folder(environ)
    for _ in range(100):
        candidate = "".join(secrets.choice(_ALPHABET) for _ in range(6))
        if not os.path.lexists(folder / candidate):
            return candidate
    raise OSError("no free session ID")  # pragma: no cover - 36**6 IDs


def encode(record: Record) -> bytes:
    data = asdict(record)
    data["state"] = record.state.value
    data["format"] = FORMAT
    return (json.dumps(data, indent=2, sort_keys=True) + "\n").encode()


def decode(raw: bytes, session_id: str) -> Record:
    try:
        data = json.loads(raw)
        owner = data["owner"]
        record = Record(
            id=data["id"],
            project_root=data["project_root"],
            created=data["created"],
            state=State(data["state"]),
            owner=Owner(int(owner["pid"]), int(owner["start"])),
            ended=data.get("ended"),
            runtime=data.get("runtime", "podman"),
            changed_files=data.get("changed_files"),
            claude_version=data.get("claude_version"),
        )
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError) as exc:
        raise BadRecord(session_id) from exc
    if data.get("format") != FORMAT or record.id != session_id:
        raise BadRecord(session_id)
    if not all(isinstance(value, str) for value in (record.project_root, record.created)):
        raise BadRecord(session_id)
    changed = record.changed_files
    if changed is not None and type(changed) is not int:
        raise BadRecord(session_id)
    try:
        parse_timestamp(record.created)
    except ValueError as exc:
        raise BadRecord(session_id) from exc
    return record


def write(environ: Mapping[str, str], record: Record) -> None:
    """Write ``session.json`` of an existing session folder, atomically (0600)."""
    if not SESSION_ID.fullmatch(record.id):
        raise ValueError("not a session ID")
    base = xdg.data_home(environ)
    with files.private_dir(base, xdg.APP, SESSIONS, record.id) as dir_fd:
        files.write_atomic(dir_fd, RECORD, encode(record))


def read(environ: Mapping[str, str], session_id: str) -> Record:
    """The session's record; ``BadRecord`` if it cannot be read (no link is followed)."""
    if not SESSION_ID.fullmatch(session_id):
        raise BadRecord(session_id)
    try:
        raw = files.read_regular(sessions_folder(environ), f"{session_id}/{RECORD}")
    except (OSError, ValueError) as exc:
        raise BadRecord(session_id) from exc
    return decode(raw, session_id)


def session_ids(environ: Mapping[str, str]) -> list[str]:
    """IDs of the kept session folders (names that are not IDs are ignored)."""
    try:
        names = os.listdir(sessions_folder(environ))
    except FileNotFoundError:
        return []
    return sorted(name for name in names if SESSION_ID.fullmatch(name))
