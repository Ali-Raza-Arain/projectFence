"""The pinned Claude Code binary (FR-SBX-010, D60, T4.2).

``update`` copies the host's ``claude`` (found on ``PATH``, resolved) into
``$XDG_DATA_HOME/projectfence/claude-bin/<version>`` (0755, in a 0700 folder) and records the
version in ``claude-bin/current``. Sessions mount that copy read-only, so the host install can
update itself without changing what runs in the sandbox.

Rules (owner decisions 2026-12-14, T4.2):
- Only a native binary (ELF) is copied: an npm install is a script that cannot run in the image.
- The version comes from running the *copy* with ``--version``: an empty environment, ``HOME`` an
  empty throwaway folder (the host's ``~/.claude`` is never read), updater and telemetry off,
  30 s. It must look like ``1.2.3``; otherwise the copy is deleted (exit 5).
- After a successful pin, older copies are deleted. A running session keeps its mounted file.
"""

import contextlib
import os
import re
import secrets
import shutil
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.system import files, xdg
from projectfence.system.run import run

FOLDER = "claude-bin"
CURRENT = "current"
VERSION = re.compile(r"\d{1,5}\.\d{1,5}\.\d{1,7}")
ELF_MAGIC = b"\x7fELF"
VERSION_SECONDS = 30.0
CHUNK = 1 << 20
BINARY_MODE = 0o755


@dataclass(frozen=True)
class Pinned:
    """The version before (``None`` the first time) and after ``pin``."""

    old: str | None
    new: str


def _environment_error(message: str, fix: str) -> ProjectFenceError:
    return ProjectFenceError(message, fix, Category.ENVIRONMENT)


def _base(environ: Mapping[str, str]) -> Path:
    return xdg.data_home(environ) / xdg.APP


def current(environ: Mapping[str, str]) -> str | None:
    """The pinned version, or ``None`` if nothing is pinned or the record is not usable."""
    folder = _base(environ) / FOLDER
    try:
        text = files.read_regular(folder, CURRENT).decode("ascii").strip()
    except (OSError, ValueError):
        return None
    return text if VERSION.fullmatch(text) else None


def current_binary(environ: Mapping[str, str]) -> Path | None:
    """The pinned binary's path, if ``current`` names a regular file; otherwise ``None``."""
    version = current(environ)
    if version is None:
        return None
    path = _base(environ) / FOLDER / version
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return None
    return path if stat.S_ISREG(mode) else None


def find_host_claude(environ: Mapping[str, str]) -> Path:
    """The host's ``claude`` on ``PATH``, with every link resolved."""
    found = shutil.which("claude", path=environ.get("PATH", ""))
    if found is None:
        raise _environment_error(
            "Claude Code (claude) was not found on PATH",
            "install Claude Code on this machine, then run 'projectfence update' again",
        )
    return Path(os.path.realpath(found))


def _copy_into(source: Path, dir_fd: int, name: str) -> None:
    """Copy ``source`` (a regular ELF file) into the new file ``name`` with mode 0755."""
    try:
        src = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except OSError:
        raise _environment_error(
            "the Claude Code binary could not be read",
            "check that claude on PATH is a readable file",
        ) from None
    try:
        if not stat.S_ISREG(os.fstat(src).st_mode):
            raise _environment_error(
                "claude on PATH is not a regular file",
                "install the native Claude Code binary",
            )
        first = os.read(src, CHUNK)
        if not first.startswith(ELF_MAGIC):
            raise _environment_error(
                "claude on PATH is not a native binary (an npm install cannot run in the sandbox)",
                "install the native Claude Code build, then run 'projectfence update' again",
            )
        out = files.create_private_file(dir_fd, name)
        try:
            chunk = first
            while chunk:
                files.write_all(out, chunk)
                chunk = os.read(src, CHUNK)
            os.fchmod(out, BINARY_MODE)
            os.fsync(out)
        finally:
            os.close(out)
    finally:
        os.close(src)


def read_version(binary: Path) -> str:
    """Run ``binary --version`` in a throwaway home; return its version (exit 5 if not 1.2.3)."""
    with tempfile.TemporaryDirectory(prefix="projectfence-version-") as home:
        result = run(
            [str(binary), "--version"],
            timeout=VERSION_SECONDS,
            env={
                "HOME": home,
                "DISABLE_AUTOUPDATER": "1",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            },
            cwd=home,
        )
    words = result.stdout.decode("ascii", errors="replace").split()
    if result.ok and words and VERSION.fullmatch(words[0]):
        return words[0]
    raise _environment_error(
        "the Claude Code version could not be read",
        "check that 'claude --version' works, then run 'projectfence update' again",
    )


def _remove_others(dir_fd: int, keep: str) -> None:
    """Delete older pinned copies and leftover temporary files; never anything else."""
    for name in os.listdir(dir_fd):
        if name in (keep, CURRENT):
            continue
        if not (VERSION.fullmatch(name) or name.startswith(".tmp-")):
            continue
        with contextlib.suppress(FileNotFoundError):
            if stat.S_ISREG(os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mode):
                os.unlink(name, dir_fd=dir_fd)


def pin(environ: Mapping[str, str]) -> Pinned:
    """Copy the host's Claude Code into ``claude-bin/<version>`` and make it current."""
    source = find_host_claude(environ)
    old = current(environ)
    base = _base(environ)
    temp = f".tmp-{secrets.token_hex(8)}"
    try:
        with files.private_dir(xdg.data_home(environ), xdg.APP, FOLDER) as dir_fd:
            _copy_into(source, dir_fd, temp)
            try:
                version = read_version(base / FOLDER / temp)
                os.replace(temp, version, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            except BaseException:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(temp, dir_fd=dir_fd)
                raise
            files.write_atomic(dir_fd, CURRENT, f"{version}\n".encode())
            _remove_others(dir_fd, version)
    except OSError:
        raise _environment_error(
            "the Claude Code binary could not be pinned",
            "check the free space and permissions of ProjectFence's data folder",
        ) from None
    return Pinned(old, version)
