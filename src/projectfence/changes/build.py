"""The change set builder (ARCHITECTURE § 7, SESSION_SPEC § 7; FR-REV-001, 002, 004, 005,
NFR-SEC-008). The workspace is hostile: it is only read, never followed, run or changed.

``build`` works in this order:

1. **Scan** the workspace without following links, leaving out the agent's ``.git``.
2. **Stage** it into a temporary index outside the workspace, starting from the trusted baseline.
   Git gets an explicit list of files, never ``add -A``: one nested repository without a commit
   makes that fail. Deleted paths are removed from the index first, so a folder that became a file
   or a symlink cannot confuse git. New files that ``.gitignore`` ignores are left out, and named.
3. **Account for every item.** Whatever is neither staged nor ignored becomes a refusal: a special
   file, a nested repository, an unreadable file, or a path git did not store. So nothing is
   dropped silently (TH-12).
4. **Write the tree** into the baseline's object store. ``ChangeSet.tree`` names the exact
   content, so ``contents`` gives the bytes the user reviewed whatever happens to the workspace
   later.
5. **Classify** the difference between the baseline and that tree, and check every path.

Paths are raw workspace text: escape them to print.
"""

import contextlib
import os
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path

from projectfence.changes import hostcode
from projectfence.changes.links import leads_outside
from projectfence.changes.protected import Protected, Refused, read_session_policy
from projectfence.errors import Category, ProjectFenceError
from projectfence.policy import PolicyError, load
from projectfence.system.files import Kind as ItemKind
from projectfence.system.files import scan
from projectfence.system.git import nul_separated
from projectfence.workspace.baseline import WORKSPACE, baseline_git

_LINK = "120000"
_NONE = "000000"
_BATCH = 64 * 1024 * 1024  # bytes of content read from git at a time


class ChangeKind(Enum):
    ADDED = "added"
    CHANGED = "changed"
    DELETED = "deleted"
    RENAMED = "renamed"


@dataclass(frozen=True)
class Change:
    """One changed file. Modes are git's: 100644, 100755 (executable) or 120000 (symlink)."""

    path: str
    kind: ChangeKind
    old_path: str | None = None  # for a rename
    old_mode: str | None = None  # None when added
    new_mode: str | None = None  # None when deleted
    lines_added: int = 0
    lines_deleted: int = 0
    binary: bool = False
    size: int = 0  # bytes of the new content, or of the old one when deleted
    target: str | None = None  # the new target, for a symlink
    host_code: str | None = None  # why it deserves a closer look (SESSION_SPEC § 5)
    blob: str = field(default="", compare=False)  # the git object of that content

    @property
    def mode_changed(self) -> bool:
        return None not in (self.old_mode, self.new_mode) and self.old_mode != self.new_mode


@dataclass(frozen=True)
class Refusal:
    """One reason why apply will refuse. ``path`` is empty when it is not about one path."""

    path: str
    reason: Refused


@dataclass(frozen=True)
class ChangeSet:
    changes: tuple[Change, ...]  # sorted by path
    refusals: tuple[Refusal, ...]  # sorted by path; empty means nothing here stops an apply
    ignored: tuple[str, ...]  # left out; a folder ends with "/"
    tree: str  # the git tree of the reviewed content, in the baseline's object store

    @property
    def lines_added(self) -> int:
        return sum(change.lines_added for change in self.changes)

    @property
    def lines_deleted(self) -> int:
        return sum(change.lines_deleted for change in self.changes)

    def counts(self) -> dict[str, int]:
        """The fields of the audit event ``changes.summary`` (SESSION_SPEC § 6.2): no names."""
        kinds = {kind.value: 0 for kind in ChangeKind}
        for change in self.changes:
            kinds[change.kind.value] += 1
        return {
            **kinds,
            "binary": sum(change.binary for change in self.changes),
            "host_code": sum(change.host_code is not None for change in self.changes),
            "refused": len(self.refusals),
            "lines_added": self.lines_added,
            "lines_deleted": self.lines_deleted,
        }


def _text(data: bytes) -> str:
    return data.decode("utf-8", "surrogateescape")


def _records(data: bytes) -> list[str]:
    return [_text(item) for item in data.split(b"\0") if item]


def _parents(path: str) -> Iterator[str]:
    """Every parent folder of ``path``, each with a trailing ``/``."""
    at = path.find("/")
    while at >= 0:
        yield path[: at + 1]
        at = path.find("/", at + 1)


# --- 1 to 4: from the workspace to a tree ---------------------------------------------------------


@dataclass(frozen=True)
class _Staged:
    tree: str
    ignored: tuple[str, ...]
    refusals: tuple[Refusal, ...]


def _stage(session_dir: Path, index: Path) -> _Staged:
    def run(args: Sequence[str], paths: Iterable[str] | None = None) -> bytes:
        data = None if paths is None else nul_separated(paths)
        return baseline_git(session_dir, args, index_file=index, input=data).stdout

    try:
        entries = scan(session_dir / WORKSPACE, skip=frozenset({".git"}))
    except OSError:
        raise ProjectFenceError(
            "the workspace cannot be read in full",
            f"make every folder in {session_dir / WORKSPACE} readable, then try again",
            Category.ENVIRONMENT,
        ) from None
    files = {e.path: e for e in entries if e.kind in (ItemKind.FILE, ItemKind.SYMLINK)}

    run(["read-tree", "HEAD"])
    tracked = set(_records(run(["ls-files", "-z"])))
    run(["update-index", "--force-remove", "-z", "--stdin"], sorted(tracked - files.keys()))

    others = set(_records(run(["ls-files", "--others", "--exclude-standard", "-z"])))
    ignored = _records(
        run(
            [
                "ls-files",
                "--others",
                "--ignored",
                "--exclude-standard",
                "--directory",
                "--no-empty-directory",
                "-z",
            ]
        )
    )
    left_out = set(ignored)

    def is_ignored(path: str) -> bool:
        return path in left_out or any(parent in left_out for parent in _parents(path))

    refusals: dict[str, Refused] = {}
    nested: set[str] = set()
    for entry in entries:
        if is_ignored(entry.path) or is_ignored(entry.path + "/"):
            continue
        if entry.kind is ItemKind.OTHER:
            refusals[entry.path] = Refused.SPECIAL
        elif entry.path.endswith("/.git"):
            folder = entry.path.removesuffix(".git")
            nested.add(folder)
            refusals[folder] = Refused.NESTED

    wanted = []
    for path, entry in files.items():
        if path not in tracked and path not in others:
            # Ignored, inside a nested repository, or something git did not even list.
            if not is_ignored(path) and not any(parent in nested for parent in _parents(path)):
                refusals[path] = Refused.UNSUPPORTED
        elif entry.kind is ItemKind.FILE and not os.access(
            session_dir / WORKSPACE / path, os.R_OK, follow_symlinks=False
        ):
            refusals[path] = Refused.UNREADABLE
        else:
            wanted.append(path)
    run(["update-index", "--add", "-z", "--stdin"], sorted(wanted))

    # ``update-index`` skips a path it does not accept (such as ``.GIT/x``) with only a message.
    stored = set(_records(run(["ls-files", "-z"])))
    refusals.update({path: Refused.UNSUPPORTED for path in wanted if path not in stored})
    tree = run(["write-tree"]).decode("ascii").strip()
    return _Staged(
        tree,
        tuple(sorted(ignored, key=os.fsencode)),
        tuple(Refusal(path, reason) for path, reason in refusals.items()),
    )


# --- 5: from two trees to changes -----------------------------------------------------------------


def _blobs(session_dir: Path, ids: Sequence[str]) -> list[bytes]:
    """The content of each blob in ``ids``, in order."""
    if not ids:
        return []
    data = baseline_git(
        session_dir, ["cat-file", "--batch"], input="".join(f"{i}\n" for i in ids).encode()
    ).stdout
    out = []
    at = 0
    for _ in ids:
        end = data.index(b"\n", at)
        size = int(data[at:end].split()[2])
        out.append(data[end + 1 : end + 1 + size])
        at = end + 1 + size + 1
    return out


def _sizes(session_dir: Path, ids: Sequence[str]) -> list[int]:
    if not ids:
        return []
    data = baseline_git(
        session_dir,
        ["cat-file", "--batch-check=%(objectsize)"],
        input="".join(f"{i}\n" for i in ids).encode(),
    ).stdout
    return [int(line) for line in data.split()]


def _links(session_dir: Path, tree: str) -> dict[str, str]:
    """Every symlink in ``tree``: path -> target."""
    found = {}
    for record in _records(baseline_git(session_dir, ["ls-tree", "-r", "-z", tree]).stdout):
        meta, path = record.split("\t", 1)
        mode, _, blob = meta.split(" ")
        if mode == _LINK:
            found[path] = blob
    targets = _blobs(session_dir, list(found.values()))
    return {path: _text(target) for path, target in zip(found, targets, strict=True)}


def _classify(session_dir: Path, tree: str, links: dict[str, str]) -> list[Change]:
    """Parse one ``diff --raw --numstat -z``: the raw records, then the line counts."""
    output = baseline_git(
        session_dir,
        ["diff", "--raw", "--numstat", "-z", "--no-abbrev", "--find-renames", "HEAD", tree, "--"],
    ).stdout
    fields = iter(output.split(b"\0"))
    raw: list[tuple[str, str, str, str | None, str]] = []  # old mode, new mode, blob, old, path
    counts: dict[str, tuple[bytes, bytes]] = {}
    for item in fields:
        if item.startswith(b":"):
            old_mode, new_mode, old_blob, new_blob, status = item[1:].decode("ascii").split(" ")
            first = _text(next(fields))
            renamed = status.startswith("R")
            path = _text(next(fields)) if renamed else first
            blob = old_blob if new_mode == _NONE else new_blob
            raw.append((old_mode, new_mode, blob, first if renamed else None, path))
        elif item:
            added, deleted, name = item.split(b"\t", 2)
            if not name:  # a rename: the old and the new path follow
                next(fields)
                name = next(fields)
            counts[_text(name)] = (added, deleted)

    sizes = _sizes(session_dir, [blob for _, _, blob, _, _ in raw])
    changes = []
    for (old_mode, new_mode, blob, old_path, path), size in zip(raw, sizes, strict=True):
        added, deleted = counts[path]
        if old_path is not None:
            kind = ChangeKind.RENAMED
        elif old_mode == _NONE:
            kind = ChangeKind.ADDED
        elif new_mode == _NONE:
            kind = ChangeKind.DELETED
        else:
            kind = ChangeKind.CHANGED
        binary = added == b"-"
        changes.append(
            Change(
                path=path,
                kind=kind,
                old_path=old_path,
                old_mode=None if old_mode == _NONE else old_mode,
                new_mode=None if new_mode == _NONE else new_mode,
                lines_added=0 if binary else int(added),
                lines_deleted=0 if binary else int(deleted),
                binary=binary,
                size=size,
                target=links.get(path),
                host_code=hostcode.why(path) or (hostcode.why(old_path) if old_path else None),
                blob=blob,
            )
        )
    return sorted(changes, key=lambda change: os.fsencode(change.path))


def _protected(changes: Iterable[Change], policies: Sequence[Protected]) -> dict[str, Refused]:
    """Every touched path that a policy protects."""
    found = {}
    for change in changes:
        for touched in (change.old_path, change.path):
            if touched is None:
                continue
            reasons = [policy.refuses(touched) for policy in policies]
            reason = next((item for item in reasons if item is not None), None)
            if reason is not None:
                found[touched] = reason
    return found


def _ordered(refusals: dict[str, Refused]) -> tuple[Refusal, ...]:
    return tuple(Refusal(path, refusals[path]) for path in sorted(refusals, key=os.fsencode))


def build(session_dir: Path, policies: Sequence[Protected]) -> ChangeSet:
    """The change set of the session in ``session_dir``, checked against every policy given."""
    folder = Path(tempfile.mkdtemp(prefix="changes-", dir=session_dir))  # 0700
    index = folder / "index"
    try:
        staged = _stage(session_dir, index)
    finally:
        for leftover in (index, folder / "index.lock"):
            with contextlib.suppress(FileNotFoundError):
                leftover.unlink()
        folder.rmdir()

    links, before = _links(session_dir, staged.tree), _links(session_dir, "HEAD")
    changes = _classify(session_dir, staged.tree, links)
    refusals = {refusal.path: refusal.reason for refusal in staged.refusals}
    for path, target in links.items():
        # An untouched link counts too, if a change elsewhere made it lead outside.
        if leads_outside(path, links) and not (
            before.get(path) == target and leads_outside(path, before)
        ):
            refusals[path] = Refused.OUTSIDE_LINK
    refusals.update(_protected(changes, policies))
    return ChangeSet(tuple(changes), _ordered(refusals), staged.ignored, staged.tree)


def _policies(session_dir: Path, root: Path) -> tuple[list[Protected], list[Refusal]]:
    """The session's own policy and the current one of ``root`` (owner decision 2026-12-19). One
    that cannot be read is a refusal, not an error. A project that is gone has no current policy."""
    policies: list[Protected] = []
    problems: list[Refusal] = []
    submodules: tuple[str, ...] = ()
    try:
        saved = read_session_policy(session_dir)
        submodules = saved.submodules
        policies.append(saved)
    except (OSError, ValueError):
        problems.append(Refusal("", Refused.NO_SESSION_POLICY))
    if root.is_dir():
        try:
            policies.append(Protected.of(load(root), submodules))
        except (PolicyError, OSError):
            problems.append(Refusal("", Refused.BAD_POLICY))
    return policies, problems


def change_set(session_dir: Path, root: Path) -> ChangeSet:
    """The change set, checked against both policies, so it can be reviewed even when apply will
    refuse it."""
    policies, problems = _policies(session_dir, root)
    built = build(session_dir, policies)
    return replace(built, refusals=(*problems, *built.refusals))


def recheck(session_dir: Path, root: Path, built: ChangeSet) -> ChangeSet:
    """``built`` with the policies read and checked again (architecture § 8 step 6). The workspace
    is not read again: what was reviewed stays what is applied."""
    policies, problems = _policies(session_dir, root)
    refusals = {item.path: item.reason for item in built.refusals if item.path}
    refusals.update(_protected(built.changes, policies))
    return replace(built, refusals=(*problems, *_ordered(refusals)))


def contents(session_dir: Path, changes: Iterable[Change]) -> Iterator[tuple[Change, bytes]]:
    """The reviewed new content of each change (for a symlink, its target), read from the
    baseline's object store, never from the workspace. Deleted files are left out."""
    batch: list[Change] = []
    size = 0
    for change in changes:
        if change.new_mode is None:
            continue
        if batch and size + change.size > _BATCH:
            yield from zip(batch, _blobs(session_dir, [c.blob for c in batch]), strict=True)
            batch, size = [], 0
        batch.append(change)
        size += change.size
    yield from zip(batch, _blobs(session_dir, [c.blob for c in batch]), strict=True)
