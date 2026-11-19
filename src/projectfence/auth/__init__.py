"""Login and per-project Claude Code config (FR-AUTH-001 to 006, D57, T4.3).

- One private credentials file, ``$XDG_DATA_HOME/projectfence/auth/.credentials.json`` (0600 in a
  0700 folder). It is bind-mounted alone into the session's config folder. Claude Code writes
  the login into it in place (T4.3 spike: same inode before and after ``/login``).
- One config folder per project, ``claude/<project-id>/`` (0700), mounted as
  ``CLAUDE_CONFIG_DIR``: settings, onboarding state and history stay with their project.
- ``--api-key-env`` reads ``ANTHROPIC_API_KEY`` here; it is never stored (FR-AUTH-002).
- ``logout`` deletes every stored login: the shared file and each project folder's
  ``.credentials.json`` (owner decision 2026-12-14). History and settings stay.
- The host's ``~/.claude`` is never read, copied or mounted (FR-AUTH-003): nothing here looks at
  ``HOME`` except through the XDG data folder.
"""

import contextlib
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.system import files, xdg

AUTH = "auth"
CONFIGS = "claude"
CREDENTIALS = ".credentials.json"
API_KEY = "ANTHROPIC_API_KEY"
PROJECT_ID = re.compile(r"[0-9a-f]{64}")


def _base(environ: Mapping[str, str]) -> Path:
    return xdg.data_home(environ) / xdg.APP


def _storage_error() -> ProjectFenceError:
    return ProjectFenceError(
        "ProjectFence's login folder could not be prepared",
        "check the permissions of ProjectFence's data folder",
        Category.ENVIRONMENT,
    )


def credentials_file(environ: Mapping[str, str]) -> Path:
    """The shared credentials file, created empty (0600) if missing. An existing one must be a
    regular file (not a link); its mode is forced back to 0600."""
    try:
        with files.private_dir(xdg.data_home(environ), xdg.APP, AUTH) as dir_fd:
            try:
                fd = files.create_private_file(dir_fd, CREDENTIALS)
            except FileExistsError:
                flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                fd = os.open(CREDENTIALS, flags, dir_fd=dir_fd)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                        raise _storage_error()
                    os.fchmod(fd, files.FILE_MODE)
                finally:
                    os.close(fd)
            else:
                os.close(fd)
    except OSError:
        raise _storage_error() from None
    return _base(environ) / AUTH / CREDENTIALS


def project_config(environ: Mapping[str, str], project_id: str) -> Path:
    """The project's own Claude Code config folder (0700), created if missing."""
    if not PROJECT_ID.fullmatch(project_id):
        raise ValueError("not a project ID")
    try:
        with files.private_dir(xdg.data_home(environ), xdg.APP, CONFIGS, project_id):
            pass
    except OSError:
        raise _storage_error() from None
    return _base(environ) / CONFIGS / project_id


def api_key(environ: Mapping[str, str]) -> str:
    """``ANTHROPIC_API_KEY`` for ``run --api-key-env`` (exit 5 if unset or empty)."""
    key = environ.get(API_KEY, "")
    if not key.strip():
        raise ProjectFenceError(
            f"--api-key-env was given, but {API_KEY} is not set",
            f"set {API_KEY}, or run without --api-key-env to use the stored login",
            Category.ENVIRONMENT,
        )
    return key


def stored_logins(environ: Mapping[str, str]) -> list[Path]:
    """Every stored login file that is not empty: the shared one and any in a project folder.
    Only regular files are listed; nothing is followed."""
    base = _base(environ)
    candidates = [base / AUTH / CREDENTIALS]
    with contextlib.suppress(OSError):
        candidates += [
            base / CONFIGS / name / CREDENTIALS
            for name in sorted(os.listdir(base / CONFIGS))
            if PROJECT_ID.fullmatch(name)
        ]
    found = []
    for path in candidates:
        with contextlib.suppress(OSError):
            info = os.lstat(path)
            if stat.S_ISREG(info.st_mode) and info.st_size > 0:
                found.append(path)
    return found


def logout(environ: Mapping[str, str]) -> int:
    """Delete every stored login (FR-AUTH-005), empty mount-point stubs included. Returns how
    many non-empty logins were deleted. A link in a login's place is removed, never followed."""
    deleted = len(stored_logins(environ))
    base = _base(environ)
    targets = [base / AUTH / CREDENTIALS]
    with contextlib.suppress(OSError):
        targets += [
            base / CONFIGS / name / CREDENTIALS
            for name in os.listdir(base / CONFIGS)
            if PROJECT_ID.fullmatch(name)
        ]
    for path in targets:
        with contextlib.suppress(FileNotFoundError):
            mode = os.lstat(path).st_mode
            if stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                os.unlink(path)  # unlink never follows a link
    return deleted
