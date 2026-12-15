"""Private files, atomic writes, and reading without following links (NFR-SEC-006, NFR-SEC-008).

Private folders and files (TH-24):
- ``private_dir(base, *names)`` creates ``base`` and its missing parents with mode 0700 (the
  XDG base directory rule), then walks ``names`` below it by file descriptor. Each named folder
  must be a real folder (not a symlink) owned by the user. It is forced to 0700 with ``fchmod``,
  whatever the umask. An existing ``base`` keeps its mode, because it is usually a folder such as
  ``~/.local/state`` that other programs share.
- ``create_private_file`` makes a new file with ``O_EXCL | O_NOFOLLOW`` and forces 0600.
- ``create_new`` makes a new, ordinary (umask) file and never overwrites anything (T2.4).
- ``write_atomic`` writes a private file through a temporary file in the same folder, ``fsync``
  and a rename, so a reader sees the old record or the new one, never half of one. A symlink at
  the target name is replaced, never followed.

Reading a hostile tree (golden rule 3):
- ``open_regular``, ``read_regular`` and ``read_link`` walk a relative path one name at a time with
  ``O_NOFOLLOW``. A symlink anywhere on the way, a ``..`` segment, or a final item that is not a
  regular file is refused. FIFOs are never opened, so a planted FIFO cannot hang the host.
- ``scan`` lists a tree without following links. Each item is a regular file, a folder, a
  symlink (with its target, read as text, never followed), or "other" (a device, FIFO or
  socket) for the caller to refuse (SESSION_SPEC § 4). If the tree changes under it, it raises.

``root`` must be a real folder, not a symlink: resolve the user's path first. Errors are
``OSError`` (from the system, or raised here with an errno) and ``ValueError`` for a malformed
name or path. Messages raised here never contain a path, but an ``OSError`` from the system
carries the hostile name in ``filename``: never print an ``OSError`` as text.
"""

import contextlib
import errno
import os
import secrets
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

DIR_MODE = 0o700
FILE_MODE = 0o600
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_NEW_FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOCTTY
_APPEND_FLAGS = (
    os.O_WRONLY
    | os.O_APPEND
    | os.O_CREAT
    | os.O_NOFOLLOW
    | os.O_CLOEXEC
    | os.O_NONBLOCK
    | os.O_NOCTTY
)

type StrPath = str | os.PathLike[str]


class Kind(Enum):
    """What an item in a scanned tree is."""

    FILE = "file"
    DIR = "dir"
    SYMLINK = "symlink"
    OTHER = "other"  # device, FIFO or socket


@dataclass(frozen=True)
class Entry:
    """One item found by ``scan``. ``path`` is relative to the root, with ``/`` separators."""

    path: str
    kind: Kind
    stat: os.stat_result
    target: str | None = None  # the link text, for a symlink only


def _check_name(name: str) -> None:
    """Refuse anything but a single, ordinary path component."""
    if not name or name in (".", "..") or "/" in name or "\0" in name:
        raise ValueError("a name must be one path component, not '.', '..' or empty")


def _components(relpath: str) -> list[str]:
    """Split a relative path for a descriptor walk. ``..`` would climb out of the root fd."""
    if "\0" in relpath or relpath.startswith("/"):
        raise ValueError("expected a relative path without NUL")
    parts = [part for part in relpath.split("/") if part not in ("", ".")]
    if not parts or ".." in parts:
        raise ValueError("a path must name an item and contain no '..' segment")
    return parts


def _make_base(base: StrPath) -> None:
    """Create ``base`` and every missing parent with mode 0700 (never more, whatever the umask)."""
    missing = []
    current = Path(os.path.abspath(base))
    while not current.exists():
        missing.append(current)
        current = current.parent
    for folder in reversed(missing):
        with contextlib.suppress(FileExistsError):
            os.mkdir(folder, DIR_MODE)


def _open_private_dir(name: str, parent_fd: int) -> int:
    """Create (if needed) and open ``name`` under ``parent_fd`` as a private, user-owned folder."""
    with contextlib.suppress(FileExistsError):
        os.mkdir(name, DIR_MODE, dir_fd=parent_fd)
    fd = os.open(name, _DIR_FLAGS, dir_fd=parent_fd)  # a symlink fails (ELOOP or ENOTDIR)
    try:
        if os.fstat(fd).st_uid != os.getuid():
            raise OSError(errno.EPERM, "a folder is owned by someone else")
        os.fchmod(fd, DIR_MODE)  # never rely on the umask
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextlib.contextmanager
def private_dir(base: StrPath, *names: str) -> Iterator[int]:
    """Yield an open descriptor of ``base/names...``, each name a private folder (see above)."""
    if not names:
        raise ValueError("name at least one private folder below the base")
    for name in names:
        _check_name(name)
    _make_base(base)
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for name in names:
            child = _open_private_dir(name, fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def create_private_file(dir_fd: int, name: str) -> int:
    """Create the new file ``name`` in ``dir_fd`` with mode 0600 and return a write descriptor.

    Fails if ``name`` exists, even as a symlink.
    """
    _check_name(name)
    fd = os.open(name, _NEW_FILE_FLAGS, FILE_MODE, dir_fd=dir_fd)
    try:
        os.fchmod(fd, FILE_MODE)
    except BaseException:
        os.close(fd)
        os.unlink(name, dir_fd=dir_fd)
        raise
    return fd


def open_private_append(dir_fd: int, name: str) -> int:
    """Open ``name`` in ``dir_fd`` for appending, creating it with mode 0600 if needed (T1.8).

    An existing ``name`` must be a regular file (not a symlink or a FIFO) owned by the user. It is
    forced to 0600. ``O_NONBLOCK`` makes a planted FIFO fail at once instead of hanging.
    """
    _check_name(name)
    fd = os.open(name, _APPEND_FLAGS, FILE_MODE, dir_fd=dir_fd)  # a symlink fails (ELOOP)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        if info.st_uid != os.getuid():
            raise OSError(errno.EPERM, "a file is owned by someone else")
        os.fchmod(fd, FILE_MODE)
        os.set_blocking(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def write_all(fd: int, data: bytes) -> None:
    """Write all of ``data`` to ``fd``, however many calls it takes."""
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def write_atomic(dir_fd: int, name: str, data: bytes) -> None:
    """Replace ``name`` in ``dir_fd`` with a private (0600) file holding ``data``, atomically."""
    _check_name(name)
    temp = f".tmp-{secrets.token_hex(8)}"
    fd = create_private_file(dir_fd, temp)
    try:
        try:
            write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temp, dir_fd=dir_fd)
        raise
    os.fsync(dir_fd)  # make the rename itself durable


SHARED_FILE_MODE = 0o666  # before the umask: an ordinary project file, meant to be committed


def create_new(root: StrPath, name: str, data: bytes) -> None:
    """Create the new regular file ``root/name`` holding ``data`` (T2.4, FR-POL-002).

    - Never overwrites: ``O_EXCL`` fails with ``FileExistsError`` if ``name`` exists as anything,
      even a dangling symlink, which is never followed.
    - ``root`` itself is opened with ``O_NOFOLLOW``, so a symlink in its place is refused.
    - The mode is ``SHARED_FILE_MODE`` less the umask, like any file the user creates.
    - If writing fails, the half-written file is removed, but only if ``name`` is still the file
      this call created.
    """
    _check_name(name)
    dir_fd = os.open(root, _DIR_FLAGS)
    try:
        fd = os.open(name, _NEW_FILE_FLAGS, SHARED_FILE_MODE, dir_fd=dir_fd)
        try:
            created = os.fstat(fd)
            write_all(fd, data)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            with contextlib.suppress(OSError):
                now = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                if (now.st_dev, now.st_ino) == (created.st_dev, created.st_ino):
                    os.unlink(name, dir_fd=dir_fd)
            raise
        os.close(fd)
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


@contextlib.contextmanager
def open_parent(root: StrPath, relpath: str) -> Iterator[tuple[int, str]]:
    """The folder that holds ``root/relpath``, as a descriptor, and the last name (T5.4). Follows no
    link on the way. What the caller then does with both stays inside ``root``."""
    parts = _components(relpath)
    fd = os.open(root, _DIR_FLAGS)
    try:
        for part in parts[:-1]:
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, parts[-1]
    finally:
        os.close(fd)


def open_regular(root: StrPath, relpath: str) -> int:
    """Open the regular file ``root/relpath`` for reading, following no link on the way."""
    parts = _components(relpath)
    fd = os.open(root, _DIR_FLAGS)
    try:
        for part in parts[:-1]:
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)  # a symlink fails (ELOOP or ENOTDIR)
            os.close(fd)
            fd = child
        # Check the type before opening: opening a FIFO would wait for a writer.
        if not stat.S_ISREG(os.stat(parts[-1], dir_fd=fd, follow_symlinks=False).st_mode):
            raise OSError(errno.EINVAL, "not a regular file")
        file_fd = os.open(parts[-1], _READ_FLAGS, dir_fd=fd)
    finally:
        os.close(fd)
    try:
        if not stat.S_ISREG(os.fstat(file_fd).st_mode):  # swapped since the check
            raise OSError(errno.EINVAL, "not a regular file")
        os.set_blocking(file_fd, True)
    except BaseException:
        os.close(file_fd)
        raise
    return file_fd


def read_link(root: StrPath, relpath: str) -> str:
    """The target of the symlink ``root/relpath``, as text, following no link on the way (T2.7).

    A parent that is a symlink fails (``ELOOP`` or ``ENOTDIR``); a final item that is not a
    symlink fails with ``EINVAL``.
    """
    parts = _components(relpath)
    fd = os.open(root, _DIR_FLAGS)
    try:
        for part in parts[:-1]:
            child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        return os.readlink(parts[-1], dir_fd=fd)
    finally:
        os.close(fd)


def read_regular(root: StrPath, relpath: str) -> bytes:
    """Read the whole regular file ``root/relpath`` (see ``open_regular``)."""
    with os.fdopen(open_regular(root, relpath), "rb") as handle:
        return handle.read()


def _kind(mode: int) -> Kind:
    if stat.S_ISREG(mode):
        return Kind.FILE
    if stat.S_ISDIR(mode):
        return Kind.DIR
    if stat.S_ISLNK(mode):
        return Kind.SYMLINK
    return Kind.OTHER


def scan(root: StrPath, *, skip: frozenset[str] = frozenset()) -> list[Entry]:
    """List every item below ``root``, parents before children, names sorted, links unfollowed.
    A name in ``skip`` is left out, with everything below it, but only directly under ``root``.

    Only the folders on the current path are open, so a wide tree does not use many descriptors.
    """
    entries: list[Entry] = []
    stack: list[tuple[int, str, Iterator[str]]] = []

    def push(fd: int, prefix: str) -> None:
        try:
            names = iter(sorted(os.listdir(fd)))
        except BaseException:
            os.close(fd)
            raise
        stack.append((fd, prefix, names))

    try:
        push(os.open(root, _DIR_FLAGS), "")
        while stack:
            fd, prefix, names = stack[-1]
            name = next(names, None)
            if name is None:
                stack.pop()
                os.close(fd)
                continue
            if not prefix and name in skip:
                continue
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            kind = _kind(info.st_mode)
            target = os.readlink(name, dir_fd=fd) if kind is Kind.SYMLINK else None
            entries.append(Entry(prefix + name, kind, info, target))
            if kind is Kind.DIR:
                child = os.open(name, _DIR_FLAGS, dir_fd=fd)
                opened = os.fstat(child)
                if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                    os.close(child)
                    raise OSError(errno.ESTALE, "the tree changed while it was scanned")
                push(child, prefix + name + "/")
    finally:
        for fd, _, _ in stack:
            os.close(fd)
    return entries
