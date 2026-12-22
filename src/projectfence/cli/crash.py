"""Private crash logs for internal errors (CLI_SPEC § 2, exit 1).

A bug's details go only to a file readable by the user, never to the terminal. Even there, only
exception types and code locations are written, never exception messages or source lines,
because those can hold workspace text or a secret (golden rule 6, CODING_STANDARDS § 4; owner
decision 2026-11-12).

Location (ARCHITECTURE § 4.1): ``<XDG state folder>/projectfence/crash/<UTC time>-<pid>.log``.
The state folder comes from ``system.xdg`` and is never relative. The folders and the file are
made by ``system.files``: real, user-owned folders forced to 0700, and a new 0600 file (T1.7).
Any failure raises ``OSError``, and the caller then reports that the details could not be saved.
"""

import os
import sys
import time
import traceback
from collections.abc import Mapping
from pathlib import Path

import projectfence
from projectfence.system.files import create_private_file, private_dir
from projectfence.system.xdg import APP, state_home

__all__ = ["audit_fields", "describe_exception", "state_home", "write_crash_log"]

MAX_AUDIT_FRAMES = 20  # endless recursion must not fill the log
_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(projectfence.__file__)))


def _short_path(name: str, home: str) -> str:
    """Hide the package root, the Python install and the home folder, so a pasted log does not
    reveal the user name."""
    for prefix, label in (
        (_PACKAGE_ROOT, ""),
        (sys.base_prefix, "<python>"),
        (sys.prefix, "<venv>"),
        (home, "~"),
    ):
        root = prefix.rstrip(os.sep)
        if root and name.startswith(root + os.sep):
            rest = name[len(root) + 1 :]
            return f"{label}/{rest}" if label else rest
    return name


def _kind(exc: BaseException) -> str:
    return f"{type(exc).__module__}.{type(exc).__qualname__}"


def locations(exc: BaseException, home: str = "") -> list[str]:
    """The stack frames of ``exc``, outermost first: file, line and function, no source."""
    frames = traceback.StackSummary.extract(
        traceback.walk_tb(exc.__traceback__), lookup_lines=False
    )
    return [f"{_short_path(item.filename, home)}:{item.lineno} in {item.name}" for item in frames]


def audit_fields(exc: BaseException, home: str = "") -> dict[str, object]:
    """The fields of the ``internal.error`` event: the innermost frames, never the message."""
    return {"error_type": _kind(exc), "locations": locations(exc, home)[-MAX_AUDIT_FRAMES:]}


def describe_exception(exc: BaseException, home: str = "") -> str:
    """Describe ``exc`` and its chain by type and stack frames only: no messages, no source."""
    chain: list[BaseException] = []
    current: BaseException | None = exc
    while current is not None and all(current is not seen for seen in chain):
        chain.append(current)
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    blocks = []
    for item in reversed(chain):  # oldest first, as Python prints it
        lines = [f"{_kind(item)} (message withheld)"]
        lines += [f"  {where}" for where in locations(item, home)]
        blocks.append("\n".join(lines))
    return "\n\nwhich led to:\n".join(blocks) + "\n"


def write_crash_log(details: str, environ: Mapping[str, str]) -> Path:
    """Write ``details`` to a new private crash log and return its path. Raises ``OSError``."""
    base = state_home(environ)
    name = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}.log"
    with private_dir(base, APP, "crash") as crash_fd:
        fd = create_private_file(crash_fd, name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace") as handle:
                handle.write(details)
        except BaseException:
            os.unlink(name, dir_fd=crash_fd)  # no half-written logs
            raise
    return base / APP / "crash" / name
