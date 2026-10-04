"""Private crash logs for internal errors (CLI_SPEC § 2, exit 1).

A bug's details go only to a file readable by the user, never to the terminal. Even there, only
exception types and code locations are written, never exception messages or source lines,
because those can hold workspace text or a secret (golden rule 6, CODING_STANDARDS § 4; owner
decision 2026-11-12).

Location (ARCHITECTURE § 4.1): ``$XDG_STATE_HOME/projectfence/crash/<UTC time>-<pid>.log``. If
``XDG_STATE_HOME`` is unset or not absolute, ``$HOME/.local/state`` is used. If ``HOME`` is not
absolute either, the home folder from the password database is used. A relative path is never
used, so a log can never land in the current folder, which is usually a project (golden rule 1).

Folders are walked with file descriptors, never by name. ``projectfence/`` and ``crash/`` must
be real folders (not symlinks) owned by the user. They are forced to 0700, and the file is
created 0600 with ``O_EXCL | O_NOFOLLOW``. Any failure raises ``OSError``, and the caller then
reports that the details could not be saved. T1.7 moves this code onto the shared ``system``
helpers.
"""

import contextlib
import errno
import os
import pwd
import sys
import time
import traceback
from collections.abc import Mapping
from pathlib import Path

import projectfence

_DIR_MODE = 0o700
_FILE_MODE = 0o600
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
_PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(projectfence.__file__)))


def state_home(environ: Mapping[str, str]) -> Path:
    """Return the absolute XDG state folder (see the module docstring). Raises ``OSError``."""
    configured = environ.get("XDG_STATE_HOME", "")
    if os.path.isabs(configured):
        return Path(configured)
    home = environ.get("HOME", "")
    if not os.path.isabs(home):
        try:
            home = pwd.getpwuid(os.getuid()).pw_dir
        except KeyError as exc:
            raise OSError(errno.ENOENT, "no home folder") from exc
    if not os.path.isabs(home):
        raise OSError(errno.ENOENT, "no absolute home folder")
    return Path(home) / ".local" / "state"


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
        kind = type(item)
        lines = [f"{kind.__module__}.{kind.__qualname__} (message withheld)"]
        frames = traceback.StackSummary.extract(
            traceback.walk_tb(item.__traceback__), lookup_lines=False
        )
        for frame in frames:
            lines.append(f"  {_short_path(frame.filename, home)}:{frame.lineno} in {frame.name}")
        blocks.append("\n".join(lines))
    return "\n\nwhich led to:\n".join(blocks) + "\n"


def _open_private_dir(name: str, parent_fd: int) -> int:
    """Create (if needed) and open ``name`` under ``parent_fd`` as a private, user-owned folder."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(name, _DIR_MODE, dir_fd=parent_fd)
    fd = os.open(name, _DIR_FLAGS, dir_fd=parent_fd)  # fails on a symlink (ELOOP or ENOTDIR)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise OSError(errno.EPERM, "a log folder is owned by someone else")
        os.fchmod(fd, _DIR_MODE)  # never rely on the umask
    except BaseException:
        os.close(fd)
        raise
    return fd


def write_crash_log(details: str, environ: Mapping[str, str]) -> Path:
    """Write ``details`` to a new private crash log and return its path. Raises ``OSError``."""
    base = state_home(environ)
    base.mkdir(mode=_DIR_MODE, parents=True, exist_ok=True)  # only new folders get 0700
    name = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + f"-{os.getpid()}.log"
    opened: list[int] = []
    try:
        opened.append(os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        opened.append(_open_private_dir("projectfence", opened[-1]))
        opened.append(_open_private_dir("crash", opened[-1]))
        crash_fd = opened[-1]
        fd = os.open(name, _FILE_FLAGS, _FILE_MODE, dir_fd=crash_fd)
        try:
            os.fchmod(fd, _FILE_MODE)
            handle = os.fdopen(fd, "w", encoding="utf-8", errors="backslashreplace")
        except BaseException:
            os.close(fd)
            os.unlink(name, dir_fd=crash_fd)
            raise
        try:
            with handle:
                handle.write(details)
        except BaseException:
            os.unlink(name, dir_fd=crash_fd)  # no half-written logs
            raise
    finally:
        for fd_to_close in reversed(opened):
            os.close(fd_to_close)
    return base / "projectfence" / "crash" / name
