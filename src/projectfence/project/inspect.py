"""Inspect the original project before a copy (SESSION_SPEC § 3 step 5 and § 4; FR-WS-009, 010).

``inspect(root)`` asks hardened git (``system.git``) for:
- the tracked files (``ls-files --stage``). Submodules are the ``160000`` entries; their own
  tracked files come from ``--recurse-submodules`` and are marked ``SUBMODULE`` (read-only, D38);
- the untracked files that git does not ignore (``ls-files --others --exclude-standard``);
- the ignored files (``--others --ignored``), for the ``include`` list (T2.6);
- whether anything is uncommitted (``status --porcelain``, with the attributes neutralized, so
  no filter program named in the repository's config runs), and which files are Git LFS files
  (``check-attr filter`` reads attributes and runs nothing; git-lfs is not needed).

Every list is NUL-separated, so any file name is read exactly. git lists a separate repository
inside the project (not a submodule) as one ``path/`` entry: it is never copied (D64).

Each listed path is then looked at on disk with ``lstat``, one folder at a time, without following
any link: a path below a symlinked folder counts as ``MISSING``. Symlink targets are read, never
followed, and judged with ``_outside``. The result describes the moment of inspection. The copy
must still read with the descriptor helpers of ``system.files``.

Paths in the result come from the project and can hold any character: escape them before they
reach a terminal (``ProjectWarning.text`` is raw).
"""

import enum
import os
import posixpath
import stat
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.system.git import git, nul_separated
from projectfence.system.paths import inside

GITLINK = "160000"


class Origin(enum.Enum):
    """Why a path is a copy candidate."""

    TRACKED = "tracked"
    UNTRACKED = "untracked"  # not ignored
    SUBMODULE = "submodule"  # tracked by a submodule: copied read-only (D38)
    IGNORED = "ignored"  # gitignored, but matched by ``include`` (T2.6)


class Kind(enum.Enum):
    """What is on disk at a path, seen without following links."""

    FILE = "file"
    SYMLINK = "symlink"
    SPECIAL = "special"  # device, FIFO or socket: never copied
    MISSING = "missing"  # nothing copyable: deleted, a folder now, or below a symlinked folder


@dataclass(frozen=True)
class Item:
    """One copy candidate."""

    path: str  # relative to the root, "/"-separated
    origin: Origin
    kind: Kind
    target: str | None = None  # the symlink's target, as text; never followed
    outside: bool = False  # a symlink whose target leaves the project
    lfs: bool = False


class WarningKind(enum.Enum):
    UNCOMMITTED = "uncommitted"
    SUBMODULE = "submodule"
    SUBMODULE_EMPTY = "submodule-empty"
    NESTED = "nested"
    OUTSIDE_LINK = "outside-link"
    EXCLUDED_LINK = "excluded-link"  # T2.6, from the copy plan
    GIT_LINK = "git-link"  # T2.6, from the copy plan (owner decision 2026-12-04)
    HARD_LINK = "hard-link"  # T2.7, from the copier (owner decision 2026-12-04)
    LFS = "lfs"
    SPECIAL = "special"


@dataclass(frozen=True)
class ProjectWarning:
    """One warning of SESSION_SPEC § 4. ``text`` holds raw project paths: escape it to print."""

    kind: WarningKind
    path: str = ""
    count: int = 0

    @property
    def text(self) -> str:
        match self.kind:
            case WarningKind.UNCOMMITTED:
                return "the project has uncommitted changes; the copy includes them as they are"
            case WarningKind.SUBMODULE:
                return f"submodule {self.path} is copied read-only"
            case WarningKind.SUBMODULE_EMPTY:
                return f"submodule {self.path} is not checked out; nothing of it is copied"
            case WarningKind.NESTED:
                return (
                    f"{self.path} is a separate git repository inside the project and is not copied"
                )
            case WarningKind.OUTSIDE_LINK:
                return f"symlink {self.path} points outside the project and is not copied"
            case WarningKind.EXCLUDED_LINK:
                return f"symlink {self.path} points to an excluded file and is not copied"
            case WarningKind.GIT_LINK:
                return f"symlink {self.path} points into .git and is not copied"
            case WarningKind.HARD_LINK:
                return f"{self.path} is a hard link to a file that is not copied, and is not copied"
            case WarningKind.LFS:
                files = "file is" if self.count == 1 else "files are"
                return f"{self.count} Git LFS {files} copied as checked out"
            case WarningKind.SPECIAL:
                return f"{self.path} is a special file and is not copied"


@dataclass(frozen=True)
class Project:
    """What ``inspect`` found. Lists are sorted by path."""

    root: Path
    items: tuple[Item, ...]  # tracked, untracked and submodule files
    ignored: tuple[str, ...]  # gitignored files, candidates only through ``include`` (T2.6)
    submodules: tuple[str, ...]
    nested: tuple[str, ...]  # separate repositories that git does not ignore (D64)
    ignored_nested: tuple[str, ...]  # the same, but ignored: only an ``include`` makes them news
    uncommitted: bool

    def warnings(self) -> tuple[ProjectWarning, ...]:
        """The warnings to print before copying, in a fixed order (SESSION_SPEC § 4)."""
        out: list[ProjectWarning] = []
        if self.uncommitted:
            out.append(ProjectWarning(WarningKind.UNCOMMITTED))
        for sub in self.submodules:
            filled = any(
                i.origin is Origin.SUBMODULE and i.path.startswith(sub + "/") for i in self.items
            )
            out.append(
                ProjectWarning(
                    WarningKind.SUBMODULE if filled else WarningKind.SUBMODULE_EMPTY, sub
                )
            )
        out += [ProjectWarning(WarningKind.NESTED, path) for path in self.nested]
        for item in self.items:
            if item.kind is Kind.SYMLINK and item.outside:
                out.append(ProjectWarning(WarningKind.OUTSIDE_LINK, item.path))
        lfs = sum(1 for item in self.items if item.lfs)
        if lfs:
            out.append(ProjectWarning(WarningKind.LFS, count=lfs))
        out += [
            ProjectWarning(WarningKind.SPECIAL, i.path)
            for i in self.items
            if i.kind is Kind.SPECIAL
        ]
        return tuple(out)


# --- Parsing git's output (pure; tested against tests/fixtures/captured/) ------------------------


def _bad_output() -> ProjectFenceError:
    return ProjectFenceError(
        "git listed the project in a form ProjectFence does not understand",
        "check the repository with 'git status'; if it looks fine, report this",
        Category.PROJECT,
    )


def _check_path(path: str) -> str:
    """A normal relative path, or a project error. git never lists anything else; fail closed."""
    parts = path.split("/")
    if not path or path.startswith("/") or any(p in ("", ".", "..") for p in parts):
        raise _bad_output()
    if ".git" in parts:
        raise _bad_output()
    return path


def split_nul(data: bytes) -> list[str]:
    """Split NUL-terminated output into paths (bytes that are not UTF-8 become surrogates)."""
    if not data:
        return []
    if not data.endswith(b"\0"):
        raise _bad_output()
    return [os.fsdecode(part) for part in data[:-1].split(b"\0")]


def parse_stage(data: bytes) -> dict[str, str]:
    """``ls-files -z --stage`` → ``{path: mode}``. A path in conflict (several stages) is one
    entry."""
    out: dict[str, str] = {}
    for record in split_nul(data):
        head, sep, path = record.partition("\t")
        fields = head.split(" ")
        if not sep or len(fields) != 3 or not fields[0].isdigit():
            raise _bad_output()
        out[_check_path(path)] = fields[0]
    return out


def parse_others(data: bytes) -> tuple[list[str], list[str]]:
    """``ls-files -z --others`` → (files, separate repositories). git lists a repository as
    ``path/``."""
    files: list[str] = []
    repos: list[str] = []
    for path in split_nul(data):
        if path.endswith("/"):
            repos.append(_check_path(path[:-1]))
        else:
            files.append(_check_path(path))
    return files, repos


def parse_lfs(data: bytes) -> set[str]:
    """``check-attr -z --stdin filter`` → the paths whose filter is ``lfs``."""
    fields = split_nul(data)
    if len(fields) % 3:
        raise _bad_output()
    return {
        fields[i]
        for i in range(0, len(fields), 3)
        if fields[i + 1] == "filter" and fields[i + 2] == "lfs"
    }


# --- Looking at the disk --------------------------------------------------------------------------


class _Disk:
    """``lstat`` one folder at a time, never through a symlinked folder. Folder answers are kept."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.folders: dict[str, bool] = {"": True}

    def _real_folder(self, rel: str) -> bool:
        known = self.folders.get(rel)
        if known is not None:
            return known
        parent = posixpath.dirname(rel)
        result = False
        if self._real_folder(parent):
            try:
                result = stat.S_ISDIR(os.lstat(self.root / rel).st_mode)
            except OSError:
                result = False
        self.folders[rel] = result
        return result

    def look(self, path: str) -> tuple[Kind, str | None]:
        if not self._real_folder(posixpath.dirname(path)):
            return Kind.MISSING, None
        full = self.root / path
        try:
            mode = os.lstat(full).st_mode
        except OSError:
            return Kind.MISSING, None
        if stat.S_ISREG(mode):
            return Kind.FILE, None
        if stat.S_ISLNK(mode):
            try:
                return Kind.SYMLINK, os.readlink(full)
            except OSError:
                return Kind.MISSING, None
        if stat.S_ISDIR(mode):
            return Kind.MISSING, None
        return Kind.SPECIAL, None


def _outside(root: Path, path: str, target: str) -> bool:
    """True if the symlink ``path`` -> ``target`` can lead outside the project or the workspace.

    - An absolute target always counts: in the workspace it would still point at the host.
    - A relative target that climbs above the root when read as text, such as ``../proj/a``,
      counts even if it comes back in: in the workspace the root has another name.
    - Otherwise the link is resolved on disk (``inside``), which catches chains of links.
    """
    if target.startswith("/") or "\0" in target:
        return True
    lexical = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
    if lexical == ".." or lexical.startswith("../"):
        return True
    return not inside(root, path)


# --- The inspection -------------------------------------------------------------------------------


def describe(
    root: Path,
    paths: list[str],
    origin: Origin,
    lfs: set[str] | frozenset[str] = frozenset(),
    *,
    disk: "_Disk | None" = None,
) -> list[Item]:
    """Look at ``paths`` (normal, relative, from git) on disk and describe each as an ``Item``.

    The copy plan uses it for ignored files that ``include`` asks for (T2.6).
    """
    disk = disk if disk is not None else _Disk(root)
    items = []
    for path in paths:
        kind, target = disk.look(_check_path(path))
        outside = kind is Kind.SYMLINK and target is not None and _outside(root, path, target)
        items.append(Item(path, origin, kind, target, outside, path in lfs and kind is Kind.FILE))
    return items


def _git(
    root: Path, args: list[str], data: bytes | None = None, *, neutralize: bool = False
) -> bytes:
    return git(
        args,
        cwd=root,
        input=data,
        check=True,
        category=Category.PROJECT,
        neutralize_attributes=neutralize,
    ).stdout


def inspect(root: Path) -> Project:
    """Inspect the project whose root (a real folder, from ``find_root``) is ``root``."""
    top = parse_stage(_git(root, ["ls-files", "-z", "--stage"]))
    submodules = sorted(path for path, mode in top.items() if mode == GITLINK)
    tracked = [path for path, mode in top.items() if mode != GITLINK]
    deep = parse_stage(_git(root, ["ls-files", "-z", "--stage", "--recurse-submodules"]))
    in_submodule = sorted(
        path for path, mode in deep.items() if mode != GITLINK and path not in top
    )
    untracked, nested = parse_others(
        _git(root, ["ls-files", "-z", "--others", "--exclude-standard"])
    )
    ignored, ignored_nested = parse_others(
        _git(root, ["ls-files", "-z", "--others", "--ignored", "--exclude-standard"])
    )
    # status compares contents, and so runs the clean filter of every file whose attributes name
    # one. A filter driver defined in the repository's own config would run on the host: read
    # attributes from the empty tree instead (found in T2.5). Submodules inherit the setting.
    status = _git(
        root, ["status", "-z", "--porcelain=v1", "--ignore-submodules=none"], neutralize=True
    )

    own = tracked + untracked
    lfs = (
        parse_lfs(_git(root, ["check-attr", "-z", "--stdin", "filter"], nul_separated(own)))
        if own
        else set()
    )

    disk = _Disk(root)
    items = [
        *describe(root, tracked, Origin.TRACKED, lfs, disk=disk),
        *describe(root, untracked, Origin.UNTRACKED, lfs, disk=disk),
        *describe(root, in_submodule, Origin.SUBMODULE, disk=disk),
    ]
    items.sort(key=lambda item: os.fsencode(item.path))
    return Project(
        root=root,
        items=tuple(items),
        ignored=tuple(sorted(ignored, key=os.fsencode)),
        submodules=tuple(submodules),
        nested=tuple(sorted(nested, key=os.fsencode)),
        ignored_nested=tuple(sorted(ignored_nested, key=os.fsencode)),
        uncommitted=bool(status),
    )
