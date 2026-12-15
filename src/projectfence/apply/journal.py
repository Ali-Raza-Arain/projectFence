"""The backup and the journal of one apply (ARCHITECTURE § 8 step 7, FR-APP-006, T5.4).

Both are in ``<session>/apply/`` (0700), which the sandbox never sees. The journal says, for every
touched path, what was there before and what the apply puts there. So a restore can tell three
cases apart: not written yet, written by the apply, or edited by someone else. It is complete
and on disk before the first write to the project.

A backup is copied from the original and must have the fingerprint of the session start: it is the
file the agent started from, or the apply stops before it has written anything.

Paths are raw project text: escape them to print.
"""

import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from projectfence.apply.checks import is_safe, old_path
from projectfence.changes import Change, ChangeSet, contents
from projectfence.system.files import (
    create_private_file,
    open_parent,
    open_regular,
    private_dir,
    read_regular,
    write_all,
    write_atomic,
)
from projectfence.workspace import Fingerprint

FOLDER = "apply"
JOURNAL = "journal.json"
FORMAT = 1
CHUNK = 1024 * 1024
_EXECUTABLE = "100755"
_LINK = "120000"
_TOKEN = re.compile(r"[0-9a-f]{16}")
_BACKUP = re.compile(r"old-[0-9]+")
_KINDS = frozenset({"absent", "folder", "file", "symlink", "other"})


class Stale(Exception):
    """``path`` is not what it was when it was checked."""

    def __init__(self, path: str) -> None:
        super().__init__("the project changed")
        self.path = path


class BadJournal(Exception):
    """The journal is missing, unreadable or malformed."""


@dataclass(frozen=True)
class Content:
    """What is at a path. ``mode`` and ``sha256`` are for a file, ``target`` for a symlink."""

    kind: str
    mode: int | None = None
    sha256: str | None = None
    target: str | None = None


ABSENT = Content("absent")
A_FOLDER = Content("folder")


@dataclass(frozen=True)
class Item:
    path: str
    old: Content
    new: Content
    backup: str | None = None  # the name in ``apply/``, when ``old`` is a file


@dataclass(frozen=True)
class Journal:
    token: str  # makes the names of the temporary files unique to this apply
    items: tuple[Item, ...]
    made: tuple[str, ...]  # folders the apply creates, parents first
    folders: tuple[tuple[str, int], ...]  # folders that were there, with their mode, parents first

    def temporary(self, index: int) -> str:
        """The name of the file that becomes item ``index``, in the same folder."""
        return f".projectfence-{self.token}-{index}"


def parents(path: str) -> list[str]:
    """Every parent folder of ``path``, the outermost first."""
    names = path.split("/")
    return ["/".join(names[:end]) for end in range(1, len(names))]


def look(root: Path, path: str) -> Content:
    """What is at ``root/path`` now, following no link. A path below a file or a symlink is
    absent."""
    try:
        with open_parent(root, path) as (fd, name):
            mode = os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode
            if stat.S_ISLNK(mode):
                return Content("symlink", target=os.readlink(name, dir_fd=fd))
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return ABSENT
        raise
    if stat.S_ISDIR(mode):
        return A_FOLDER
    if not stat.S_ISREG(mode):
        return Content("other")
    handle = open_regular(root, path)
    try:
        digest = hashlib.sha256()
        while chunk := os.read(handle, CHUNK):
            digest.update(chunk)
        mode = os.fstat(handle).st_mode
    finally:
        os.close(handle)
    return Content("file", mode=stat.S_IMODE(mode), sha256=digest.hexdigest())


def _umask() -> int:
    current = os.umask(0o077)
    os.umask(current)
    return current


def _new_mode(change: Change, before: Fingerprint | None, umask: int) -> int:
    """The permissions of the file that ``change`` writes.

    A file that exists keeps its own, also when it is renamed (owner decision 2026-12-20), apart
    from a reviewed change to the executable bit. Set-user-ID and set-group-ID are dropped, as the
    kernel does on a write. Any other file gets the ordinary ones, less the umask.
    """
    executable = change.new_mode == _EXECUTABLE
    if before is None or before.mode is None:
        return (0o777 if executable else 0o666) & ~umask
    mode = before.mode & 0o777
    if change.old_mode == change.new_mode:
        return mode
    return mode | (mode & 0o444) >> 2 if executable else mode & ~0o111


def _old(copied: Fingerprint) -> Content:
    if copied.type == "symlink":
        return Content("symlink", target=copied.target)
    return Content("file", mode=copied.mode, sha256=copied.sha256)


def _back_up(root: Path, item: Item, apply_fd: int) -> None:
    """Copy the original of ``item``. Raises ``Stale`` if it is not what the session copied."""
    if item.backup is None:
        return
    try:
        source = open_regular(root, item.path)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.EINVAL):
            raise Stale(item.path) from None
        raise
    try:
        target = create_private_file(apply_fd, item.backup)
        try:
            digest = hashlib.sha256()
            while chunk := os.read(source, CHUNK):
                digest.update(chunk)
                write_all(target, chunk)
            os.fsync(target)
        finally:
            os.close(target)
        if digest.hexdigest() != item.old.sha256:
            raise Stale(item.path)
    finally:
        os.close(source)


def remove(session_dir: Path) -> None:
    """Remove the backup and the journal. Missing is fine."""
    with contextlib.suppress(FileNotFoundError):
        shutil.rmtree(session_dir / FOLDER)


def _folder_mode(root: Path, path: str) -> int:
    with open_parent(root, path) as (fd, name):
        return stat.S_IMODE(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)


def _list(
    root: Path, session_dir: Path, built: ChangeSet, copied: Mapping[str, Fingerprint]
) -> Journal:
    """What the apply will do, path by path. Reads only."""
    umask = _umask()
    before = {path for change in built.changes if (path := old_path(change)) is not None}
    new: dict[str, Content] = {}
    for change, data in contents(session_dir, built.changes):
        if change.new_mode == _LINK:
            new[change.path] = Content("symlink", target=data.decode("utf-8", "surrogateescape"))
            continue
        source = old_path(change)
        mode = _new_mode(change, None if source is None else copied[source], umask)
        new[change.path] = Content("file", mode=mode, sha256=hashlib.sha256(data).hexdigest())
    needed = {folder for path in new for folder in parents(path)}
    items = []
    for index, path in enumerate(_sorted(before | new.keys())):
        if path in before:
            old = _old(copied[path])
        else:
            old = look(root, path)
            if old not in (ABSENT, A_FOLDER):
                raise Stale(path)
        after = new.get(path, A_FOLDER if path in needed else ABSENT)
        items.append(Item(path, old, after, f"old-{index}" if old.kind == "file" else None))
    emptied = {folder for path in before - new.keys() for folder in parents(path)}
    return Journal(
        secrets.token_hex(8),
        tuple(items),
        tuple(folder for folder in _sorted(needed) if look(root, folder) != A_FOLDER),
        tuple((folder, _folder_mode(root, folder)) for folder in _sorted(emptied)),
    )


def _sorted(paths: Iterable[str]) -> list[str]:
    """Parents before what is in them."""
    return sorted(paths, key=os.fsencode)


def prepare(
    root: Path, session_dir: Path, built: ChangeSet, copied: Mapping[str, Fingerprint]
) -> Journal:
    """Back up every touched original and write the journal. The project is only read. ``built``
    must have passed ``problems``. Raises ``Stale`` or ``OSError``; then nothing is left behind."""
    remove(session_dir)  # of an apply that stopped before its first write
    try:
        journal = _list(root, session_dir, built, copied)
        with private_dir(session_dir, FOLDER) as fd:
            for item in journal.items:
                _back_up(root, item, fd)
            write_atomic(fd, JOURNAL, _encode(journal))  # makes the folder durable too
        parent = os.open(session_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    except BaseException:
        remove(session_dir)
        raise
    return journal


def _encode(journal: Journal) -> bytes:
    document = {"format": FORMAT, **asdict(journal)}
    return (json.dumps(document, ensure_ascii=True, indent=1) + "\n").encode("ascii")


def _content(data: object) -> Content:
    if not isinstance(data, dict) or data.get("kind") not in _KINDS:
        raise BadJournal
    content = Content(data["kind"], data.get("mode"), data.get("sha256"), data.get("target"))
    if content.kind == "file":
        good = type(content.mode) is int and isinstance(content.sha256, str)
    elif content.kind == "symlink":
        good = isinstance(content.target, str)
    else:
        good = content in (ABSENT, A_FOLDER)
    if not good:
        raise BadJournal
    return content


def _path(value: object) -> str:
    if not isinstance(value, str) or not is_safe(value):
        raise BadJournal
    return value


def _mode(value: object) -> int:
    if type(value) is not int or not 0 <= value <= 0o7777:
        raise BadJournal
    return value


def _item(data: dict[str, object]) -> Item:
    backup = data["backup"]
    item = Item(_path(data["path"]), _content(data["old"]), _content(data["new"]))
    if item.old.kind != "file":
        return item
    if not isinstance(backup, str) or not _BACKUP.fullmatch(backup):
        raise BadJournal
    return Item(item.path, item.old, item.new, backup)


def read(session_dir: Path) -> Journal:
    """The journal of an interrupted apply. Raises ``BadJournal`` for anything unexpected."""
    try:
        data = json.loads(read_regular(session_dir / FOLDER, JOURNAL))
        token = data["token"]
        if data["format"] != FORMAT or not _TOKEN.fullmatch(token):
            raise BadJournal
        return Journal(
            token,
            tuple(_item(item) for item in data["items"]),
            tuple(_path(path) for path in data["made"]),
            tuple((_path(path), _mode(mode)) for path, mode in data["folders"]),
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise BadJournal from None
