"""The session audit log (SESSION_SPEC § 6, FR-AUD-001 to FR-AUD-005).

One JSON Lines file per session: ``<XDG state folder>/projectfence/logs/<session-id>.jsonl``,
mode 0600 in 0700 folders (``system.files``). Later commands for the same session (review,
apply, discard) append to it, and it is never removed by ProjectFence (FR-AUD-004).

Explicit fields only (CODING_STANDARDS § 4, "No secrets in logs"):
- Every event and its fields come from ``EVENTS`` (SESSION_SPEC § 6.2). An unknown event, an
  unknown or missing field, a value of the wrong type or outside its choices raises
  ``ValueError``. The message names the event and the field, never the value.
- A field whose name looks like a secret (``SECRET_NAME``) can never be logged. A test checks
  that ``EVENTS`` never gains such a field.
- A string value that looks like a secret (an API key, a token, a private key, a password
  assignment) is replaced by ``[redacted]`` before it is written: audit strips secret values
  (ARCHITECTURE § 3).
- Free-text fields (``kind``, ``cause``, ``error``, ``resource``) take fixed words from the code,
  or an exception type, never exception text (CODING_STANDARDS § 4).
- Lines are ASCII-only JSON. Control characters and non-ASCII text are written as JSON escapes,
  so one event is always one line, and printing the log cannot drive a terminal.
"""

import datetime
import json
import math
import os
import re
import threading
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType

from projectfence.system.files import open_private_append, private_dir, write_all
from projectfence.system.xdg import APP, state_home

__all__ = ["EVENTS", "REDACTED", "SECRET_NAME", "AuditLog", "log_path"]

# A field type is a name, or a set of allowed strings.
type FieldType = str | frozenset[str]

_COUNTS = (
    "added",
    "changed",
    "deleted",
    "renamed",
    "binary",
    "host_code",
    "refused",
    "lines_added",
    "lines_deleted",
)

# SESSION_SPEC § 6.2. A name ending in "?" is optional.
EVENTS: dict[str, dict[str, FieldType]] = {
    "session.created": {"project_root": "str", "projectfence_version": "str"},
    "session.failed": {"exit_code": "count"},
    "session.recovered": {},
    "warning": {"kind": "str", "path": "str"},
    "policy.loaded": {
        "source": frozenset({"file", "defaults"}),
        "excluded": "count",
        "read_only": "count",
        "included": "count",
        "allowed_domains": "count",
        "replaced": "count",
    },
    "copy.done": {"files": "count", "bytes": "count"},
    "sandbox.started": {
        "runtime": "str",
        "claude_version": "str",
        "memory_mib": "count",
        "cpus": "number",
    },
    "net.allow": {"host": "str", "port": "port"},
    "net.block": {
        "host?": "str",
        "ip?": "str",
        "port": "port",
        "reason": frozenset(
            {
                "not_allowed",
                "ip_literal",
                "private_address",
                "port",
                "bad_name",
                "unresolved",
                "bad_request",
                "too_many",
            }
        ),
    },
    "net.closed": {
        "host": "str",
        "port": "port",
        "bytes_up": "count",
        "bytes_down": "count",
        "seconds": "number",
    },
    "sandbox.ended": {"how": frozenset({"exit", "signal", "error", "blocked"}), "code": "int"},
    "changes.summary": dict.fromkeys(_COUNTS, "count"),
    "apply.refused": {"reasons": "reasons"},
    "apply.done": {"files": "count"},
    "apply.restored": {"files": "count", "cause": "str"},
    "discard.done": {},
    "cleanup.failed": {"resource": "str", "error": "str"},
    "internal.error": {"error_type": "str", "locations": "str-list"},
}

# Events where exactly one of two optional fields must be given.
_ONE_OF = {"net.block": ("host", "ip")}

SECRET_NAME = re.compile(
    r"secret|token|passw|api_?key|credential|cookie|auth|private|env", re.IGNORECASE
)

_SECRET_VALUE = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{8,}"  # Anthropic API keys and login tokens
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|AKIA[0-9A-Z]{16}"  # AWS access key IDs
    r"|gh[pousr]_[A-Za-z0-9]{20,}"  # GitHub tokens
    r"|xox[abposr]-[A-Za-z0-9-]{10,}"  # Slack tokens
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\."  # JSON Web Tokens
    r"|(?i:api[_-]?key|secret|token|passw(?:or)?d)\s*[=:]\s*\S{6,}"  # NAME=value
)
REDACTED = "[redacted]"

_SESSION_ID = re.compile(r"[a-z0-9]{6}")


def _strip(value: str) -> str:
    return REDACTED if _SECRET_VALUE.search(value) else value


def _check(event: str, name: str, kind: FieldType, value: object) -> object:
    where = f"audit event {event!r}, field {name!r}"
    if isinstance(kind, frozenset):
        if not isinstance(value, str) or value not in kind:
            raise ValueError(f"{where}: not one of the allowed values")
        return value
    if kind == "str":
        if not isinstance(value, str):
            raise ValueError(f"{where}: expected text")
        return _strip(value)
    if kind == "str-list":
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"{where}: expected a list of text")
        return [_strip(item) for item in value]
    if kind == "reasons":
        if not isinstance(value, list) or not all(
            isinstance(item, dict)
            and set(item) == {"path", "reason"}
            and all(isinstance(part, str) for part in item.values())
            for item in value
        ):
            raise ValueError(f"{where}: expected a list of {{path, reason}}")
        return [{"path": _strip(item["path"]), "reason": _strip(item["reason"])} for item in value]
    if isinstance(value, bool):  # bool is an int in Python, but never a count
        raise ValueError(f"{where}: expected a number")
    if kind == "number":
        if not isinstance(value, int | float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{where}: expected a finite number, zero or more")
        return value
    if not isinstance(value, int):
        raise ValueError(f"{where}: expected a whole number")
    if kind == "count" and value < 0:
        raise ValueError(f"{where}: expected zero or more")
    if kind == "port" and not 0 <= value <= 65535:
        raise ValueError(f"{where}: expected a port number")
    return value


def _validated(event: str, fields: Mapping[str, object]) -> dict[str, object]:
    schema = EVENTS.get(event)
    if schema is None:
        raise ValueError(f"unknown audit event {event!r}")
    known = {name.rstrip("?"): (kind, name.endswith("?")) for name, kind in schema.items()}
    for name in fields:
        if SECRET_NAME.search(name):
            raise ValueError(f"audit event {event!r}: a field named like a secret is refused")
        if name not in known:
            raise ValueError(f"audit event {event!r}: unknown field {name!r}")
    out: dict[str, object] = {}
    for name, (kind, optional) in known.items():
        if name not in fields:
            if not optional:
                raise ValueError(f"audit event {event!r}: missing field {name!r}")
            continue
        out[name] = _check(event, name, kind, fields[name])
    pair = _ONE_OF.get(event)
    if pair and sum(name in out for name in pair) != 1:
        raise ValueError(f"audit event {event!r}: give exactly one of {pair}")
    return out


def _check_session(session: str) -> None:
    if not _SESSION_ID.fullmatch(session):
        raise ValueError("a session ID is six lowercase letters and digits")


def log_path(session: str, environ: Mapping[str, str]) -> Path:
    """Where the log of ``session`` lives (SESSION_SPEC § 6.1)."""
    _check_session(session)
    return state_home(environ) / APP / "logs" / f"{session}.jsonl"


class AuditLog:
    """An open session log. Use ``AuditLog.open`` and close it, or use it as a context manager."""

    def __init__(self, fd: int, session: str) -> None:
        self._fd = fd
        self._session = session
        self._lock = threading.Lock()  # the gateway reports from its own thread

    @classmethod
    def open(cls, session: str, environ: Mapping[str, str]) -> "AuditLog":
        """Open (or create) the log of ``session`` for appending. Raises ``OSError``."""
        _check_session(session)
        with private_dir(state_home(environ), APP, "logs") as logs_fd:
            fd = open_private_append(logs_fd, f"{session}.jsonl")
        return cls(fd, session)

    def write(self, event: str, /, **fields: object) -> None:
        """Append one event. Raises ``ValueError`` for anything the schema does not allow."""
        now = datetime.datetime.now(datetime.UTC).isoformat(timespec="milliseconds")
        record = {
            "ts": now.replace("+00:00", "Z"),
            "session": self._session,
            "event": event,
            **_validated(event, fields),
        }
        line = json.dumps(record, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        with self._lock:
            if self._fd < 0:
                raise ValueError("the audit log is closed")
            write_all(self._fd, (line + "\n").encode("ascii"))

    def try_write(self, event: str, /, **fields: object) -> bool:
        """``write``, for an outcome that has already happened: a log that cannot be written (a full
        disk) must change neither the cleanup nor the exit code. Returns whether it was written."""
        try:
            self.write(event, **fields)
        except OSError:
            return False
        return True

    def close(self) -> None:
        """Close the log. Safe to call more than once."""
        with self._lock:
            if self._fd >= 0:
                os.close(self._fd)
                self._fd = -1

    def __enter__(self) -> "AuditLog":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
