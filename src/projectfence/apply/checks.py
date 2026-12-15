"""The checks before an apply (ARCHITECTURE § 8; FR-APP-002 to 005, 009, 012; T5.3).

Everything here only reads. ``problems`` returns every reason to refuse, never just the first, so
the user sees all of them at once (FR-APP-010). It runs before the approval and again right before
writing, because the original may change while the prompt waits.

1. **What the change set itself says:** protected paths, outside symlinks, special files.
2. **Every path stays inside the project.** Each parent folder must be a real folder in the
   original, or not be there yet. A symlink on the way is refused wherever it leads, because the
   original can hold links that were never copied.
3. **Freshness.** A file that the change set changes or deletes must still be exactly what was
   copied (type, mode, SHA-256 or link target). A path it adds must still be free. Both together
   mean that the change set fits: the original equals the baseline wherever it is touched, so no
   separate dry run is needed (owner decision 2026-12-19, ADR-0005).
4. **Symlinks** are resolved again, now through the links that exist only in the original.

``changed_elsewhere`` finds the other copied files that changed: a warning only (FR-APP-005).
"""

import hashlib
import os
import stat
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from projectfence.changes import Change, ChangeKind, ChangeSet, Refused
from projectfence.changes.links import leads_outside
from projectfence.system.files import Kind, open_regular, read_link, scan
from projectfence.workspace import Fingerprint, read_fingerprints

_CHUNK = 1024 * 1024


class Blocked(Enum):
    """Why the original no longer takes a change. The value is the text shown to the user."""

    CHANGED = "changed in the project since the session started"
    EXISTS = "is new here, but now exists in the project"
    IN_THE_WAY = "a folder on its path is a file or a symlink in the project"
    UNSAFE = "not a path inside the project"
    UNKNOWN = "not in the record of copied files"
    NO_FINGERPRINTS = "the record of copied files is missing or damaged"


@dataclass(frozen=True)
class Problem:
    """One reason to refuse. ``path`` is raw text, and empty when it is not about one path."""

    path: str
    reason: Refused | Blocked

    @property
    def code(self) -> str:
        """The reason in the audit log (``apply.refused``)."""
        return self.reason.name.lower()


def load_fingerprints(session_dir: Path) -> dict[str, Fingerprint] | None:
    """The copied files by path, or ``None`` if the record is missing or damaged."""
    try:
        return {item.path: item for item in read_fingerprints(session_dir)}
    except (OSError, ValueError, AttributeError, TypeError, RecursionError):
        return None


def is_fresh(root: Path, copied: Fingerprint) -> bool:
    """The original still holds exactly what was copied. Anything unreadable is not fresh."""
    try:
        if copied.type == "symlink":
            return read_link(root, copied.path) == copied.target
        fd = open_regular(root, copied.path)
    except (OSError, ValueError):
        return False
    try:
        if stat.S_IMODE(os.fstat(fd).st_mode) != copied.mode:
            return False
        digest = hashlib.sha256()
        while chunk := os.read(fd, _CHUNK):
            digest.update(chunk)
    except OSError:
        return False
    finally:
        os.close(fd)
    return digest.hexdigest() == copied.sha256


def old_path(change: Change) -> str | None:
    """The path that must be fresh: the file that is changed, deleted or moved away."""
    if change.kind is ChangeKind.ADDED:
        return None
    return change.path if change.old_path is None else change.old_path


def removed_paths(changes: Iterable[Change]) -> set[str]:
    """Paths that are gone after the apply."""
    return {
        path
        for change in changes
        if change.kind in (ChangeKind.DELETED, ChangeKind.RENAMED)
        and (path := old_path(change)) is not None
    }


def is_safe(path: str) -> bool:
    """A normal relative path, with no ``.git`` in it."""
    names = path.split("/")
    return "\0" not in path and not any(
        name in ("", ".", "..") or name.lower() == ".git" for name in names
    )


def _free(root: Path, path: str, removed: set[str]) -> Blocked | None:
    """Why the new ``path`` cannot be created in the original, or ``None``.

    A file that this change set removes does not count, so a file can become a folder. A folder in
    the way is fine only if removing those files leaves nothing in it.
    """
    names = path.split("/")
    for end in range(1, len(names) + 1):
        current = "/".join(names[:end])
        try:
            mode = os.lstat(root / current).st_mode
        except FileNotFoundError:
            return None  # nothing here, so nothing below it either
        except OSError:
            return Blocked.IN_THE_WAY
        if current in removed:
            return None
        if end < len(names):
            if not stat.S_ISDIR(mode):
                return Blocked.IN_THE_WAY
        elif not stat.S_ISDIR(mode):
            return Blocked.EXISTS
    try:
        entries = scan(root / path)
    except OSError:
        return Blocked.EXISTS
    for entry in entries:
        full = f"{path}/{entry.path}"
        if entry.kind is Kind.DIR:
            if not any(item.startswith(full + "/") for item in removed):
                return Blocked.EXISTS
        elif full not in removed:
            return Blocked.EXISTS
    return None if entries else Blocked.EXISTS


class _LinksAfter(Mapping[str, str]):
    """The symlinks of the original as they will be after the apply, read when asked for."""

    def __init__(self, root: Path, changes: Iterable[Change], removed: set[str]) -> None:
        self._root = root
        self.new = {change.path: change.target for change in changes if change.target is not None}
        self._touched = removed | {change.path for change in changes}

    def __getitem__(self, path: str) -> str:
        if path in self.new:
            return self.new[path]
        if path not in self._touched:
            try:
                return read_link(self._root, path)
            except (OSError, ValueError):
                pass
        raise KeyError(path)

    def __iter__(self) -> Iterator[str]:
        return iter(self.new)

    def __len__(self) -> int:
        return len(self.new)


def problems(
    root: Path, copied: Mapping[str, Fingerprint] | None, built: ChangeSet
) -> tuple[Problem, ...]:
    """Every reason to refuse ``built`` for the project at ``root``, sorted by path, one per path.
    Empty means that it can be applied now."""
    found: dict[str, Refused | Blocked] = {}
    general = [Problem("", item.reason) for item in built.refusals if not item.path]
    for refusal in built.refusals:
        if refusal.path:
            found[refusal.path] = refusal.reason
    if copied is None:
        general.append(Problem("", Blocked.NO_FINGERPRINTS))

    removed = removed_paths(built.changes)
    links = _LinksAfter(root, built.changes, removed)
    for change in built.changes:
        before = old_path(change)
        touched = {change.path} if before is None else {change.path, before}
        unsafe = [path for path in touched if not is_safe(path)]
        if unsafe:
            found.update(dict.fromkeys(unsafe, Blocked.UNSAFE))
            continue
        if before is not None and copied is not None:
            fingerprint = copied.get(before)
            if fingerprint is None:
                found.setdefault(before, Blocked.UNKNOWN)
            elif not is_fresh(root, fingerprint):
                found.setdefault(before, Blocked.CHANGED)
        if change.kind in (ChangeKind.ADDED, ChangeKind.RENAMED):
            blocked = _free(root, change.path, removed)
            if blocked is not None:
                found.setdefault(change.path, blocked)
        if change.path in links.new and leads_outside(change.path, links):
            found.setdefault(change.path, Refused.OUTSIDE_LINK)
    ordered = sorted(found, key=os.fsencode)
    return (*general, *(Problem(path, found[path]) for path in ordered))


def changed_elsewhere(
    root: Path, copied: Mapping[str, Fingerprint], built: ChangeSet
) -> tuple[str, ...]:
    """Copied files that changed or went away in the original, and that the change set does not
    touch. Files that are new in the original are not looked for (owner decision 2026-12-19)."""
    touched = {path for c in built.changes for path in (c.path, c.old_path) if path is not None}
    return tuple(
        path
        for path, item in sorted(copied.items(), key=lambda pair: os.fsencode(pair[0]))
        if path not in touched and not is_fresh(root, item)
    )
