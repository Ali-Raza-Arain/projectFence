"""Writing an approved change set, and undoing it (ARCHITECTURE § 8 steps 8 and 9; FR-APP-004, 006,
007, 008, 009, NFR-REL-003, T5.4).

This is the only code that writes to the original project, apart from ``init`` (golden rule 1).

- Every path is reached through folder descriptors, following no link, so nothing is written
  outside the project even if a folder is swapped for a link meanwhile.
- A file is written to a temporary name in its own folder, then renamed: a reader sees the old file
  or the new one, never half of one.
- Right before a file is replaced or deleted it is looked at once more, so an edit made during the
  apply is not lost: it stops the apply.
- Git is never used here: no commit, no staging, no conversion (FR-APP-008, ADR-0005).

``restore`` can itself be interrupted and repeated. It only touches what the journal names.
"""

import contextlib
import errno
import hashlib
import os
import stat
from collections.abc import Set as AbstractSet
from pathlib import Path

from projectfence.apply.journal import (
    A_FOLDER,
    ABSENT,
    FOLDER,
    Content,
    Item,
    Journal,
    Stale,
    look,
    parents,
)
from projectfence.changes import ChangeSet, contents
from projectfence.system.files import create_private_file, open_parent, read_regular, write_all

_GONE = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)


def _put(root: Path, path: str, temporary: str, content: Content, data: bytes) -> None:
    """Make ``path`` the file or symlink ``content``, in one step."""
    with open_parent(root, path) as (folder, name):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=folder)  # of a restore that was cut short
        try:
            if content.kind == "symlink":
                os.symlink(data, temporary, dir_fd=folder)
            else:
                fd = create_private_file(folder, temporary)
                try:
                    write_all(fd, data)
                    os.fchmod(fd, 0o600 if content.mode is None else content.mode)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            os.replace(temporary, name, src_dir_fd=folder, dst_dir_fd=folder)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary, dir_fd=folder)
            raise
        os.fsync(folder)


def _delete(root: Path, path: str) -> None:
    """Delete the file or symlink ``path``. Missing is fine."""
    try:
        with open_parent(root, path) as (folder, name):
            os.unlink(name, dir_fd=folder)
            os.fsync(folder)
    except OSError as exc:
        if exc.errno not in _GONE:
            raise


def _delete_folder(root: Path, path: str) -> None:
    """Delete the folder ``path`` if it is there and empty."""
    try:
        with open_parent(root, path) as (folder, name):
            os.rmdir(name, dir_fd=folder)
            os.fsync(folder)
    except OSError as exc:
        if exc.errno not in (*_GONE, errno.ENOTEMPTY, errno.EEXIST):
            raise


class Writer:
    """One apply. ``touched`` holds the paths it has written or deleted so far (or was about to),
    which are the only ones a restore after a failure may change."""

    def __init__(self, root: Path, session_dir: Path, built: ChangeSet, journal: Journal) -> None:
        self._root = root
        self._session_dir = session_dir
        self._built = built
        self._journal = journal
        self.touched: set[str] = set()

    def _claim(self, item: Item) -> None:
        """The path must still be as the journal says: the last look before it changes. A folder
        that had to go is gone by now."""
        expected = ABSENT if item.old == A_FOLDER else item.old
        if look(self._root, item.path) != expected:
            raise Stale(item.path)
        self.touched.add(item.path)

    def write(self) -> None:
        """Bring the project to the reviewed state, then check every path. Raises ``Stale`` or
        ``OSError``; the caller then restores."""
        items = {item.path: (index, item) for index, item in enumerate(self._journal.items)}
        written = [path for path, (_, item) in items.items() if item.new not in (ABSENT, A_FOLDER)]
        for path in items.keys() - set(written):
            self._claim(items[path][1])
            _delete(self._root, path)
        needed = {folder for path in written for folder in parents(path)}
        for folder, _ in reversed(self._journal.folders):
            if folder not in needed:
                _delete_folder(self._root, folder)
        for folder in self._journal.made:
            with open_parent(self._root, folder) as (parent, name):
                os.mkdir(name, 0o777, dir_fd=parent)  # less the umask
                os.fsync(parent)
        for change, data in contents(self._session_dir, self._built.changes):
            index, item = items[change.path]
            if item.new.kind == "file" and hashlib.sha256(data).hexdigest() != item.new.sha256:
                raise Stale(item.path)  # the session's own store changed
            self._claim(item)
            _put(self._root, item.path, self._journal.temporary(index), item.new, data)
        for item in self._journal.items:
            if look(self._root, item.path) != item.new:
                raise Stale(item.path)


def edited(root: Path, journal: Journal, only: AbstractSet[str] | None = None) -> tuple[str, ...]:
    """The paths that are neither the old version, nor the new one, nor gone: someone edited them
    after the apply stopped. ``only`` limits it to the paths this apply has touched."""
    return tuple(
        item.path
        for item in journal.items
        if (only is None or item.path in only)
        and look(root, item.path) not in (item.old, item.new, ABSENT)
    )


def _old_data(session_dir: Path, item: Item) -> bytes:
    if item.old.target is not None:
        return item.old.target.encode("utf-8", "surrogateescape")
    data = read_regular(session_dir / FOLDER, item.backup or "")
    if hashlib.sha256(data).hexdigest() != item.old.sha256:
        raise OSError(errno.EIO, "a backup is damaged")
    return data


def _make_folder(root: Path, path: str, mode: int) -> None:
    with open_parent(root, path) as (parent, name):
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, 0o700, dir_fd=parent)
            os.fsync(parent)
        fd = os.open(
            name,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
            dir_fd=parent,
        )
        try:
            if stat.S_IMODE(os.fstat(fd).st_mode) != mode:
                os.fchmod(fd, mode)
        finally:
            os.close(fd)


def restore(
    root: Path, session_dir: Path, journal: Journal, only: AbstractSet[str] | None = None
) -> None:
    """Bring every touched path back to what it was, whatever is there now: ask about ``edited``
    paths first. Raises ``OSError`` or ``Stale`` if it cannot; the backup then stays, and it can
    run again."""
    items = [item for item in journal.items if only is None or item.path in only]
    for index, item in enumerate(journal.items):  # temporary files of an apply that was killed
        folder, slash, _ = item.path.rpartition("/")
        _delete(root, folder + slash + journal.temporary(index))
    for item in items:
        if item.old in (ABSENT, A_FOLDER) and look(root, item.path) not in (ABSENT, A_FOLDER):
            _delete(root, item.path)
    for folder in reversed(journal.made):
        _delete_folder(root, folder)  # one that holds someone's new file stays
    for folder, mode in journal.folders:
        _make_folder(root, folder, mode)
    indexes = {item.path: index for index, item in enumerate(journal.items)}
    for item in items:
        if item.old not in (ABSENT, A_FOLDER) and look(root, item.path) != item.old:
            data = _old_data(session_dir, item)
            _put(root, item.path, journal.temporary(indexes[item.path]), item.old, data)
    for item in items:
        if look(root, item.path) != item.old:
            raise Stale(item.path)
