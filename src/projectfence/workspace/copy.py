"""The copier: session folder, workspace and fingerprints (ARCHITECTURE § 4.1 and § 4.3;
FR-WS-002, FR-WS-005, FR-WS-006, FR-WS-008, FR-WS-011).

``create_workspace(plan, environ, session_id)``:

1. **Session folder** ``$XDG_DATA_HOME/projectfence/sessions/<id>/`` (0700), new, registered with
   the tracker *before* it is created, so a failed or interrupted setup removes it. The caller
   releases the handle once the workspace must stay (ARCHITECTURE § 11). ProjectFence never picks
   ``/tmp`` itself; an ``XDG_DATA_HOME`` the user sets is respected (owner decision 2026-12-04).
2. **Hard links** (owner decision 2026-12-04): a regular file with more links than names in the
   copy set has a name that is not copied, such as an excluded ``.env``. It is skipped and warned,
   so excluded content never appears under another name (FR-WS-011). Names that are all copied
   become independent files.
3. **Copy**, reading the original with ``system.files`` (no link followed on the way, FIFOs never
   opened) and writing ``workspace/`` by descriptor (``O_EXCL | O_NOFOLLOW``):
   - regular files: content, mode 0755 if the owner may run the original, else 0644;
   - symlinks: the planned target text, re-read and compared;
   - folders: 0755, created as needed; empty folders are not copied.
   If a file is gone or has another type than planned, the copy stops: the project changed
   (exit 4). An unreadable file stops it too, naming the file (exit 4). A write failure is exit 5.
   Last, each entry of the policy's ``replace`` (D68): the stand-in's content at the excluded path.
   The excluded file is never opened. A stand-in with a second hard link is refused: the other
   name can be the excluded file itself. A replacement has no fingerprint: apply never touches it.
4. **Fingerprints**: SHA-256 of exactly the bytes copied, with the original's mode and type, or
   the target for a symlink. Written to ``fingerprints`` (0600, JSON) for apply's freshness check
   (FR-APP-003).
"""

import contextlib
import errno
import hashlib
import json
import os
import re
import shutil
import stat
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.project import Kind, ProjectWarning, WarningKind
from projectfence.system.files import (
    open_regular,
    private_dir,
    read_link,
    write_all,
    write_atomic,
)
from projectfence.system.tracker import TRACKER, Handle
from projectfence.system.xdg import APP, data_home
from projectfence.workspace.plan import Decision, Plan

SESSION_ID = re.compile(r"[a-z0-9]{6}")
WORKSPACE = "workspace"
RECORD = "session.json"  # written by ``sessions.records``
FINGERPRINTS = "fingerprints"
FINGERPRINTS_VERSION = 1
FILE_MODE = 0o644
EXEC_MODE = 0o755
FOLDER_MODE = 0o755
CHUNK = 1024 * 1024

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_NEW_FILE = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC


@dataclass(frozen=True)
class Fingerprint:
    """One copied original file. ``mode`` and ``sha256`` for a file; ``target`` for a symlink."""

    path: str
    type: str  # "file" or "symlink"
    mode: int | None = None
    sha256: str | None = None
    target: str | None = None


@dataclass(frozen=True)
class Workspace:
    session_dir: Path
    path: Path  # session_dir / "workspace"
    fingerprints: tuple[Fingerprint, ...]
    warnings: tuple[ProjectWarning, ...]  # the hard links that were skipped
    handle: Handle  # release it once the workspace must stay


# --- Errors ---------------------------------------------------------------------------------------


def _changed() -> ProjectFenceError:
    return ProjectFenceError(
        "the project changed while it was copied",
        "run again when nothing writes to the project",
        Category.PROJECT,
    )


def _unreadable(path: str, exc: OSError) -> ProjectFenceError:
    return ProjectFenceError(
        f"cannot read {path} ({exc.strerror or 'unknown reason'})",
        "make it readable, or exclude it in .projectfence.yaml",
        Category.PROJECT,
    )


def _read_error(path: str, exc: OSError) -> ProjectFenceError:
    if exc.errno in (errno.EACCES, errno.EPERM):
        return _unreadable(path, exc)
    return _changed()  # gone, a link or a folder now, or not a regular file


def _write_error(exc: OSError, environ: Mapping[str, str]) -> ProjectFenceError:
    return ProjectFenceError(
        f"could not write the workspace ({exc.strerror or 'unknown reason'})",
        f"free space, or check that you can write to {_data_folder(environ)}",
        Category.ENVIRONMENT,
    )


def _data_folder(environ: Mapping[str, str]) -> str:
    try:
        return str(data_home(environ) / APP)
    except OSError:
        return "the data folder"


# --- The session folder ---------------------------------------------------------------------------


def _open_up(path: Path) -> None:
    """Make every folder below ``path`` writable for the user, so that it can be removed. An agent
    can leave read-only folders (package caches do). A symlink is never followed: ``O_PATH`` with
    ``O_NOFOLLOW`` holds the folder itself, whatever its mode."""
    for _, folders, _, dir_fd in os.fwalk(path, follow_symlinks=False):
        for name in folders:  # symlinks to folders are in here too
            try:
                fd = os.open(
                    name,
                    os.O_PATH | os.O_NOFOLLOW | os.O_DIRECTORY | os.O_CLOEXEC,
                    dir_fd=dir_fd,
                )
            except NotADirectoryError:
                continue
            try:
                os.chmod(f"/proc/self/fd/{fd}", 0o700)
            finally:
                os.close(fd)


def _remove_record_last(path: Path) -> None:
    if not path.is_symlink():  # ``rmtree`` refuses one
        with os.scandir(path) as entries:
            others = [entry for entry in entries if entry.name != RECORD]
        for entry in others:
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path)
            else:
                os.unlink(entry.path)
    shutil.rmtree(path)


def _remove_tree(path: Path) -> None:
    """Remove a session folder. Missing is fine (tracker rule). ``rmtree`` never follows links.

    The record goes last, so a removal that is killed can still be recognized and finished by the
    next command (found by the SIGKILL tests, T5.6)."""
    if not shutil.rmtree.avoids_symlink_attacks:  # pragma: no cover - always true on Linux
        raise OSError(errno.ENOTSUP, "safe removal is not available")
    with contextlib.suppress(FileNotFoundError):
        try:
            _remove_record_last(path)
        except PermissionError:
            _open_up(path)
            _remove_record_last(path)


def remove_session_folder(environ: Mapping[str, str], session_id: str) -> None:
    """Remove a session folder: of a setup that never started an agent (SESSION_SPEC § 2), or after
    an apply (T5.4). Never follows links; missing is fine."""
    if not SESSION_ID.fullmatch(session_id):
        raise ValueError("a session ID is six lowercase letters and digits")
    _remove_tree(data_home(environ) / APP / "sessions" / session_id)


def create_session_folder(environ: Mapping[str, str], session_id: str) -> tuple[Path, Handle]:
    """Create the new session folder with an empty ``workspace/`` in it, both 0700.

    Registered with ``TRACKER`` first. Until this call has created the folder, a failure drops
    the registration, so a folder that was already there (another session's) is never removed.
    """
    if not SESSION_ID.fullmatch(session_id):
        raise ValueError("a session ID is six lowercase letters and digits")
    try:
        base = data_home(environ)
    except OSError as exc:
        raise _write_error(exc, environ) from None
    path = base / APP / "sessions" / session_id
    handle = TRACKER.register(f"session folder {path}", lambda: _remove_tree(path))
    created = False
    try:
        with private_dir(base, APP, "sessions") as sessions_fd:
            os.mkdir(session_id, 0o700, dir_fd=sessions_fd)  # fails if it exists
            created = True
        with private_dir(base, APP, "sessions", session_id, WORKSPACE):
            pass  # forces 0700 on the session folder and creates workspace/
    except BaseException as exc:
        if not created:
            handle.release()
        if isinstance(exc, OSError):
            raise _write_error(exc, environ) from None
        raise
    return path, handle


# --- Copying --------------------------------------------------------------------------------------


class _Tree:
    """Folders of the workspace, opened (and created, 0755) by descriptor, never through a link."""

    def __init__(self, root: Path) -> None:
        self.fds: dict[str, int] = {"": os.open(root, _DIR_FLAGS)}

    def folder(self, rel: str) -> int:
        fd = self.fds.get(rel)
        if fd is not None:
            return fd
        parent_rel, _, name = rel.rpartition("/")
        parent = self.folder(parent_rel)
        with contextlib.suppress(FileExistsError):
            os.mkdir(name, FOLDER_MODE, dir_fd=parent)
        fd = os.open(name, _DIR_FLAGS, dir_fd=parent)  # a link in its place fails
        self.fds[rel] = fd
        os.fchmod(fd, FOLDER_MODE)
        return fd

    def close(self) -> None:
        for fd in self.fds.values():
            os.close(fd)
        self.fds.clear()


def _split(path: str) -> tuple[str, str]:
    parent, _, name = path.rpartition("/")
    return parent, name


def _copy_file(
    root: Path,
    decision: Decision,
    expected: os.stat_result,
    tree: _Tree,
    environ: Mapping[str, str],
) -> Fingerprint:
    path = decision.item.path
    try:
        src = open_regular(root, path)
    except OSError as exc:
        raise _read_error(path, exc) from None
    try:
        info = os.fstat(src)
        if (info.st_dev, info.st_ino) != (expected.st_dev, expected.st_ino):
            raise _changed()
        parent, name = _split(path)
        try:
            folder = tree.folder(parent)
        except OSError as exc:
            raise _write_error(exc, environ) from None
        sha256 = _copy_content(src, info, path, folder, name, environ)
    finally:
        os.close(src)
    return Fingerprint(path, "file", mode=stat.S_IMODE(info.st_mode), sha256=sha256)


def _copy_content(
    src: int,
    info: os.stat_result,
    source: str,
    folder: int,
    name: str,
    environ: Mapping[str, str],
) -> str:
    """Copy the open file ``src`` to the new file ``name``; return the SHA-256 of the bytes.
    ``source`` is its path in the project, for the messages."""
    mode = EXEC_MODE if info.st_mode & stat.S_IXUSR else FILE_MODE
    try:
        dst = os.open(name, _NEW_FILE, mode, dir_fd=folder)
    except OSError as exc:
        raise _write_error(exc, environ) from None
    digest = hashlib.sha256()
    try:
        os.fchmod(dst, mode)
        while True:
            try:
                chunk = os.read(src, CHUNK)
            except OSError as exc:
                raise _read_error(source, exc) from None
            if not chunk:
                break
            digest.update(chunk)
            write_all(dst, chunk)
    except OSError as exc:
        raise _write_error(exc, environ) from None
    finally:
        os.close(dst)
    return digest.hexdigest()


def _copy_stand_in(
    root: Path, path: str, source: str, tree: _Tree, environ: Mapping[str, str]
) -> None:
    """Write the content of ``source`` at the excluded ``path`` (POLICY_SPEC § 5.1)."""
    try:
        src = open_regular(root, source)
    except OSError as exc:
        raise _read_error(source, exc) from None
    try:
        info = os.fstat(src)
        if info.st_nlink != 1:
            raise ProjectFenceError(
                f"{source} cannot stand in for {path}: it has a second name (a hard link)",
                "replace it with a separate copy of its content",
                Category.POLICY,
            )
        parent, name = _split(path)
        try:
            folder = tree.folder(parent)
        except OSError as exc:
            if exc.errno in (errno.ENOTDIR, errno.ELOOP):
                raise ProjectFenceError(
                    f"{path} cannot be replaced: {parent} is not a folder in the copy",
                    "remove the entry from 'replace' in .projectfence.yaml",
                    Category.POLICY,
                ) from None
            raise _write_error(exc, environ) from None
        _copy_content(src, info, source, folder, name, environ)
    finally:
        os.close(src)


def _copy_link(
    root: Path, decision: Decision, tree: _Tree, environ: Mapping[str, str]
) -> Fingerprint:
    path = decision.item.path
    try:
        target = read_link(root, path)
    except OSError as exc:
        raise _read_error(path, exc) from None
    if target != decision.item.target:
        raise _changed()
    parent, name = _split(path)
    try:
        os.symlink(target, name, dir_fd=tree.folder(parent))
    except OSError as exc:
        raise _write_error(exc, environ) from None
    return Fingerprint(path, "symlink", target=target)


def _stat_files(root: Path, decisions: list[Decision]) -> dict[str, os.stat_result]:
    """``fstat`` each regular file to copy, opened without following links."""
    out = {}
    for decision in decisions:
        path = decision.item.path
        try:
            fd = open_regular(root, path)
        except OSError as exc:
            raise _read_error(path, exc) from None
        try:
            out[path] = os.fstat(fd)
        finally:
            os.close(fd)
    return out


def copy_files(
    plan: Plan, workspace: Path, environ: Mapping[str, str]
) -> tuple[tuple[Fingerprint, ...], tuple[ProjectWarning, ...]]:
    """Copy every planned item into the empty folder ``workspace``. See the module docstring."""
    root = plan.project.root
    copied = [d for d in plan.decisions if d.copied]
    files = [d for d in copied if d.item.kind is Kind.FILE]
    links = {d.item.path for d in copied if d.item.kind is Kind.SYMLINK}
    if len(files) + len(links) != len(copied):
        raise ValueError("the plan copies something that is neither a file nor a symlink")
    stats = _stat_files(root, files)
    names = Counter((info.st_dev, info.st_ino) for info in stats.values())
    shared = {
        path for path, info in stats.items() if info.st_nlink > names[(info.st_dev, info.st_ino)]
    }
    fingerprints: list[Fingerprint] = []
    warnings: list[ProjectWarning] = []
    try:
        tree = _Tree(workspace)
    except OSError as exc:
        raise _write_error(exc, environ) from None
    try:
        for decision in copied:
            path = decision.item.path
            if path in shared:
                warnings.append(ProjectWarning(WarningKind.HARD_LINK, path))
            elif path in links:
                fingerprints.append(_copy_link(root, decision, tree, environ))
            else:
                fingerprints.append(_copy_file(root, decision, stats[path], tree, environ))
        for path, source in plan.policy.replacements:
            _copy_stand_in(root, path, source, tree, environ)
    finally:
        tree.close()
    return tuple(fingerprints), tuple(warnings)


# --- Fingerprints file ----------------------------------------------------------------------------


def _encode(fingerprints: tuple[Fingerprint, ...]) -> bytes:
    entries = []
    for fp in fingerprints:
        entry: dict[str, object] = {"path": fp.path, "type": fp.type}
        if fp.type == "file":
            entry.update(mode=fp.mode, sha256=fp.sha256)
        else:
            entry["target"] = fp.target
        entries.append(entry)
    document = {"version": FINGERPRINTS_VERSION, "files": entries}
    return (json.dumps(document, ensure_ascii=True, indent=1) + "\n").encode("ascii")


def write_fingerprints(session_dir: Path, fingerprints: tuple[Fingerprint, ...]) -> None:
    fd = os.open(session_dir, _DIR_FLAGS)
    try:
        write_atomic(fd, FINGERPRINTS, _encode(fingerprints))
    finally:
        os.close(fd)


def read_fingerprints(session_dir: Path) -> tuple[Fingerprint, ...]:
    """Read back ``fingerprints``. Anything unexpected raises ``ValueError`` (fail closed)."""
    fd = open_regular(session_dir, FINGERPRINTS)
    with os.fdopen(fd, "rb") as handle:
        document = json.loads(handle.read().decode("ascii"))
    if not isinstance(document, dict) or document.get("version") != FINGERPRINTS_VERSION:
        raise ValueError("unknown fingerprints version")
    out = []
    for entry in document.get("files", None) or []:
        kind, path = entry.get("type"), entry.get("path")
        if not isinstance(path, str) or kind not in ("file", "symlink"):
            raise ValueError("malformed fingerprint")
        if kind == "file":
            mode, sha = entry.get("mode"), entry.get("sha256")
            if not isinstance(mode, int) or not isinstance(sha, str) or len(sha) != 64:
                raise ValueError("malformed fingerprint")
            out.append(Fingerprint(path, kind, mode=mode, sha256=sha))
        else:
            target = entry.get("target")
            if not isinstance(target, str):
                raise ValueError("malformed fingerprint")
            out.append(Fingerprint(path, kind, target=target))
    return tuple(out)


# --- All of it ------------------------------------------------------------------------------------


def create_workspace(plan: Plan, environ: Mapping[str, str], session_id: str) -> Workspace:
    """Create the session folder, copy the plan into ``workspace/`` and write the fingerprints."""
    session_dir, handle = create_session_folder(environ, session_id)
    workspace = session_dir / WORKSPACE
    fingerprints, warnings = copy_files(plan, workspace, environ)
    try:
        write_fingerprints(session_dir, fingerprints)
    except OSError as exc:
        raise _write_error(exc, environ) from None
    return Workspace(session_dir, workspace, fingerprints, warnings, handle)
