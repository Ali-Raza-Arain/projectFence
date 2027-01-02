"""What differs from the baseline while the agent is still working (F-17, T7.4).

The workspace is hostile input that changes while it is read (NFR-SEC-008), so this is a look, not
the change set that ``changes.build`` makes after the session:

- The list of copied files comes from ProjectFence's own baseline repository. Git never looks at
  the workspace, so nothing in it (``.git``, ``.gitignore``, attributes) has a say, and files that
  git ignores are counted too.
- The walk follows no link, opens only folders and regular files, and never waits for a FIFO. What
  disappears meanwhile is skipped. What cannot be read is counted in ``unread``.
- A file with the size of its original is hashed once; the result is kept until its inode, size or
  times change. A file that changed a moment ago is hashed again, because the clock of the file
  system is coarse.
- Files below a folder that the copy did not have become one entry, the folder, with a count.
- ``MAX_ITEMS`` and ``MAX_DEPTH`` bound the work. Past them, ``cut`` or ``unread`` says so.
"""

import hashlib
import os
import stat
import time
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum
from itertools import islice
from pathlib import Path

from projectfence.system.files import open_parent
from projectfence.workspace.baseline import baseline_git
from projectfence.workspace.copy import WORKSPACE

MAX_ITEMS = 200_000
MAX_DEPTH = 200
FRESH_NS = 2_000_000_000
CHUNK = 1024 * 1024

_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOCTTY

type _Signature = tuple[int, int, int, int, int]


class LiveKind(Enum):
    CHANGED = "changed"
    ADDED = "added"
    DELETED = "deleted"


@dataclass(frozen=True)
class LiveChange:
    """``path`` is raw text: escape it to print. A new folder ends with ``/``."""

    kind: LiveKind
    path: str
    files: int = 1


@dataclass(frozen=True)
class Look:
    changes: tuple[LiveChange, ...]  # changed, added, deleted; each sorted by path
    unread: int = 0  # files and folders that could not be read
    cut: bool = False  # more than ``MAX_ITEMS``: the list is not complete

    def count(self, kind: LiveKind) -> int:
        return sum(change.files for change in self.changes if change.kind is kind)


@dataclass(frozen=True)
class _Original:
    mode: str
    blob: str
    size: int


@dataclass(frozen=True)
class _Item:
    path: str
    folder: int  # the descriptor of its folder, open only until the next item
    name: str
    info: os.stat_result


def _signature(info: os.stat_result) -> _Signature:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _mode(info: os.stat_result) -> str:
    """The mode git would store, or "" for what is neither a file nor a link."""
    if stat.S_ISLNK(info.st_mode):
        return "120000"
    if not stat.S_ISREG(info.st_mode):
        return ""
    return "100755" if info.st_mode & stat.S_IXUSR else "100644"


def _blob_hash(size: int) -> "hashlib._Hash":
    """Git's ID of a blob. Only compared with the baseline's own; no security rests on SHA-1."""
    return hashlib.sha1(b"blob %d\0" % size, usedforsecurity=False)


def _originals(session_dir: Path) -> dict[str, _Original]:
    found = {}
    listing = baseline_git(session_dir, ["ls-tree", "-r", "-l", "-z", "HEAD"]).stdout
    for record in listing.split(b"\0"):
        if record:
            meta, path = record.split(b"\t", 1)
            mode, kind, blob, size = meta.decode("ascii").split()
            if kind == "blob":
                found[os.fsdecode(path)] = _Original(mode, blob, int(size))
    return found


def _names(folder: int) -> list[str]:
    """The names in an open folder: never more than the walk can use, however many there are.

    That is one more than ``MAX_ITEMS``, so the walk sees that it was cut, and one for the ``.git``
    at the top, which the walk does not count."""
    with os.scandir(folder) as entries:
        return [entry.name for entry in islice(entries, MAX_ITEMS + 2)]


def _parents(path: str) -> Iterator[str]:
    """``a/`` and ``a/b/`` for ``a/b/c``."""
    at = path.find("/")
    while at != -1:
        yield path[: at + 1]
        at = path.find("/", at + 1)


class LiveTree:
    """Compares one session's workspace with its baseline, again and again."""

    def __init__(self, session_dir: Path) -> None:
        self._root = session_dir / WORKSPACE
        self._originals = _originals(session_dir)
        self._folders = {parent for path in self._originals for parent in _parents(path)}
        self._same: dict[str, tuple[_Signature, bool]] = {}
        self._unread = 0
        self._cut = False

    def look(self) -> Look:
        """Raises ``OSError`` only if the workspace itself is gone."""
        self._unread, self._cut = 0, False
        changed: list[str] = []
        added: Counter[str] = Counter()
        seen: set[str] = set()
        for item in self._walk():
            original = self._originals.get(item.path)
            if original is None:
                added[self._shown_as(item.path)] += 1
                continue
            seen.add(item.path)
            if self._differs(item, original):
                changed.append(item.path)
        deleted = [path for path in self._originals if path not in seen and self._gone(path)]
        return Look(
            (
                *(LiveChange(LiveKind.CHANGED, path) for path in sorted(changed)),
                *(LiveChange(LiveKind.ADDED, path, added[path]) for path in sorted(added)),
                *(LiveChange(LiveKind.DELETED, path) for path in sorted(deleted)),
            ),
            self._unread,
            self._cut,
        )

    def _shown_as(self, path: str) -> str:
        """The topmost folder that the copy did not have, or the path itself."""
        return next((parent for parent in _parents(path) if parent not in self._folders), path)

    def _walk(self) -> Iterator[_Item]:
        """Every file, link and special file, without the agent's own ``.git`` at the top."""
        stack: list[tuple[int, str, Iterator[str]]] = []
        items = 0
        try:
            root = os.open(self._root, _FOLDER)
            stack.append((root, "", iter(())))
            stack[0] = (root, "", iter(_names(root)))
            while stack:
                folder, prefix, names = stack[-1]
                name = next(names, None)
                if name is None:
                    os.close(stack.pop()[0])
                    continue
                if not prefix and name == ".git":
                    continue
                items += 1
                if items > MAX_ITEMS:
                    self._cut = True
                    return
                try:
                    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
                    if stat.S_ISDIR(info.st_mode):
                        if len(stack) >= MAX_DEPTH:
                            self._unread += 1
                            continue
                        child = os.open(name, _FOLDER, dir_fd=folder)
                        stack.append((child, f"{prefix}{name}/", iter(())))
                        stack[-1] = (child, f"{prefix}{name}/", iter(_names(child)))
                        continue
                except FileNotFoundError:
                    continue
                except OSError:
                    self._unread += 1
                    continue
                yield _Item(prefix + name, folder, name, info)
        finally:
            for folder, _, _ in stack:
                os.close(folder)

    def _differs(self, item: _Item, original: _Original) -> bool:
        if _mode(item.info) != original.mode or item.info.st_size != original.size:
            return True
        signature = _signature(item.info)
        known = self._same.get(item.path)
        if known is not None and known[0] == signature:
            return known[1]
        try:
            blob = self._blob(item)
        except FileNotFoundError:
            return False  # gone since: the next look says "deleted"
        except OSError:
            self._unread += 1
            return False
        newest = max(item.info.st_mtime_ns, item.info.st_ctime_ns)
        if blob is not None and time.time_ns() - newest > FRESH_NS:
            self._same[item.path] = (signature, blob != original.blob)
        else:
            self._same.pop(item.path, None)
        return blob != original.blob

    def _blob(self, item: _Item) -> str | None:
        """The git ID of the item's content, or ``None`` if it changed while it was read."""
        if stat.S_ISLNK(item.info.st_mode):
            target = os.fsencode(os.readlink(item.name, dir_fd=item.folder))
            digest = _blob_hash(len(target))
            digest.update(target)
            return digest.hexdigest()
        fd = os.open(item.name, _FILE, dir_fd=item.folder)
        try:
            if _signature(os.fstat(fd)) != _signature(item.info):  # also if it was swapped
                return None
            left = item.info.st_size
            digest = _blob_hash(left)
            while chunk := os.read(fd, min(CHUNK, left)):  # never past its first size
                digest.update(chunk)
                left -= len(chunk)
            if _signature(os.fstat(fd)) != _signature(item.info):
                return None
            return digest.hexdigest()
        finally:
            os.close(fd)

    def _gone(self, path: str) -> bool:
        """It is really not there, and not merely in a folder that could not be read."""
        try:
            with open_parent(self._root, path) as (folder, name):
                os.stat(name, dir_fd=folder, follow_symlinks=False)
        except (FileNotFoundError, NotADirectoryError):
            return True
        except OSError:
            return False
        return False
