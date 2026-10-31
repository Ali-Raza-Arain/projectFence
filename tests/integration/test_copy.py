"""T2.7: the copier and fingerprints, on builder-made repositories (real git, real files)."""

import hashlib
import json
import os
import stat
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

import projectfence.system.files as files_module
import projectfence.workspace.copy as copy_module
from projectfence.errors import ExitCode, ProjectFenceError
from projectfence.policy import PatternSet, Policy
from projectfence.project import inspect
from projectfence.system.files import Kind as EntryKind
from projectfence.system.files import scan
from projectfence.system.git import git
from projectfence.system.tracker import TRACKER
from projectfence.workspace import (
    Plan,
    create_session_folder,
    create_workspace,
    make_plan,
    read_fingerprints,
)
from support.repos import build_sample, commit, new_repo

SID = "abc123"
MARKER = b"FAKE-SECRET-not-a-real-key-123"


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    data = tmp_path / "data"
    data.mkdir()
    return {"XDG_DATA_HOME": str(data), "HOME": str(tmp_path / "home")}


def _plan(repo: Path, policy: Policy | None = None) -> Plan:
    return make_plan(inspect(repo), policy or Policy())


def _tree(root: Path) -> dict[str, tuple[str, str | None]]:
    return {e.path: (e.kind.value, e.target) for e in scan(root)}


def _error(call: object) -> ProjectFenceError:
    with pytest.raises(ProjectFenceError) as caught:
        call()  # type: ignore[operator]
    return caught.value


# --- The copy is exactly the plan -----------------------------------------------------------------


def test_the_workspace_holds_exactly_the_planned_files(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-002, FR-WS-003 (part), FR-WS-005 (part), FR-WS-006, FR-WS-008
    repo = build_sample(tmp_path / "s")
    plan = _plan(repo, replace(Policy(), include=("build/",)))
    ws = create_workspace(plan, environ, SID)
    assert ws.session_dir == Path(environ["XDG_DATA_HOME"]) / "projectfence" / "sessions" / SID
    files = {e.path: e for e in scan(ws.path) if e.kind is not EntryKind.DIR}
    planned = {d.item.path: d for d in plan.decisions if d.copied}
    assert set(files) == set(planned)
    for path, decision in planned.items():
        entry = files[path]
        if decision.item.kind.value == "symlink":
            assert (entry.kind, entry.target) == (EntryKind.SYMLINK, decision.item.target)
        else:
            assert entry.kind is EntryKind.FILE
            assert (ws.path / path).read_bytes() == (repo / path).read_bytes()
    assert "sub/lib.py" in files and "build/out.o" in files  # submodule, included ignored
    assert not (ws.path / ".git").exists()


def test_fingerprints_match_the_originals_and_round_trip(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-008
    repo = build_sample(tmp_path / "s")
    ws = create_workspace(_plan(repo), environ, SID)
    by_path = {fp.path: fp for fp in ws.fingerprints}
    for path, fp in by_path.items():
        original = repo / path
        if fp.type == "file":
            assert fp.sha256 == hashlib.sha256(original.read_bytes()).hexdigest()
            assert fp.mode == stat.S_IMODE(original.lstat().st_mode)
        else:
            assert fp.target == os.readlink(original)
    assert read_fingerprints(ws.session_dir) == ws.fingerprints
    assert stat.S_IMODE((ws.session_dir / "fingerprints").stat().st_mode) == 0o600
    document = json.loads((ws.session_dir / "fingerprints").read_text("ascii"))
    assert document["version"] == 1


def test_modes_keep_the_executable_bit_and_folders_are_private_only_at_the_top(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-006, TH-24 (part)
    repo = new_repo(tmp_path / "r")
    (repo / "bin").mkdir()
    (repo / "bin" / "run.sh").write_text("#!/bin/sh\n")
    (repo / "bin" / "run.sh").chmod(0o700)
    (repo / "notes.txt").write_text("n\n")
    (repo / "notes.txt").chmod(0o600)
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    old = os.umask(0o077)
    try:
        ws = create_workspace(_plan(repo), environ, SID)
    finally:
        os.umask(old)

    def mode(path: Path) -> int:
        return stat.S_IMODE(path.lstat().st_mode)

    assert mode(ws.session_dir) == 0o700
    assert mode(ws.path) == 0o700
    assert mode(ws.path / "bin") == 0o755
    assert mode(ws.path / "bin" / "run.sh") == 0o755
    assert mode(ws.path / "notes.txt") == 0o644


# --- No excluded content under any path (TH-02 at copy level) ------------------------------------


def _hostile(tmp_path: Path) -> Path:
    (tmp_path / "outside.txt").write_bytes(b"outside " + MARKER)
    repo = new_repo(tmp_path / "r")
    (repo / ".gitignore").write_text(".env\n")
    (repo / ".env").write_bytes(b"KEY=" + MARKER)  # ignored and excluded
    (repo / "secrets").mkdir()
    (repo / "secrets" / "db.txt").write_bytes(MARKER)
    (repo / "a.txt").write_text("a\n")
    (repo / "b.txt").write_text("b\n")
    os.link(repo / ".env", repo / "notes.txt")  # same inode as the excluded .env
    os.link(repo / "secrets" / "db.txt", repo / "cfg.txt")
    os.link(repo / "a.txt", repo / "a-copy.txt")  # both names are copied: fine
    os.link(tmp_path / "outside.txt", repo / "from-outside.txt")  # other name outside the project
    os.symlink(".env", repo / "link-env")
    os.symlink("secrets", repo / "link-secrets")
    os.symlink("secrets/db.txt", repo / "link-db")
    os.symlink("../outside.txt", repo / "link-out")
    os.symlink(str(repo / ".env"), repo / "link-abs")
    os.symlink(".git/config", repo / "link-git")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    return repo


def test_no_excluded_file_is_reachable_under_any_path(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-011, TH-02, FR-WS-005, TH-14 (part)
    repo = _hostile(tmp_path)
    ws = create_workspace(_plan(repo), environ, SID)
    exclude = PatternSet.compile(Policy().exclude)
    entries = scan(ws.path)
    assert sorted(e.path for e in entries) == [".gitignore", "a-copy.txt", "a.txt", "b.txt"]
    for entry in entries:
        assert not exclude.matches(entry.path)
        full = ws.path / entry.path
        if entry.kind is EntryKind.FILE:
            assert MARKER not in full.read_bytes()
    assert sorted(w.text for w in ws.warnings) == [
        f"{name} is a hard link to a file that is not copied, and is not copied"
        for name in ("cfg.txt", "from-outside.txt", "notes.txt")
    ]


def test_hard_links_whose_names_are_all_copied_become_independent_files(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-005 (part)
    repo = _hostile(tmp_path)
    ws = create_workspace(_plan(repo), environ, SID)
    a, copy = (ws.path / "a.txt").stat(), (ws.path / "a-copy.txt").stat()
    assert a.st_ino != copy.st_ino and a.st_nlink == copy.st_nlink == 1
    (ws.path / "a.txt").write_text("agent edit\n")
    assert (ws.path / "a-copy.txt").read_text() == "a\n"
    assert (repo / "a.txt").read_text() == "a\n"  # the original is untouched


# --- The project changes during the copy ----------------------------------------------------------


def _simple(tmp_path: Path) -> Path:
    repo = new_repo(tmp_path / "r")
    (repo / "a.txt").write_text("a\n")
    (repo / "d").mkdir()
    (repo / "d" / "x.txt").write_text("x\n")
    os.symlink("a.txt", repo / "link")
    (repo / "e").mkdir()  # holds only a symlink, so no regular file is read there first
    os.symlink("../a.txt", repo / "e" / "elink")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    return repo


CHANGED = "the project changed while it was copied"


@pytest.mark.parametrize(
    "change", ["deleted", "now a symlink", "parent now a symlink", "target", "link parent"]
)
def test_a_project_that_changes_after_planning_stops_the_copy(
    tmp_path: Path, environ: dict[str, str], change: str
) -> None:
    # Covers: FR-WS-005 (part), FR-WS-011 (part)
    repo = _simple(tmp_path)
    plan = _plan(repo)
    if change == "deleted":
        (repo / "a.txt").unlink()
    elif change == "now a symlink":
        (repo / "d" / "x.txt").unlink()
        (repo / "d" / "x.txt").symlink_to(tmp_path / "secret")
    elif change == "parent now a symlink":
        (repo / "d" / "x.txt").unlink()
        (repo / "d").rmdir()
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "x.txt").write_bytes(MARKER)
        (repo / "d").symlink_to(elsewhere)
    elif change == "target":
        (repo / "link").unlink()
        (repo / "link").symlink_to("../outside")
    else:  # a look-alike folder elsewhere, with the same link text
        (repo / "e" / "elink").unlink()
        (repo / "e").rmdir()
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "elink").symlink_to("../a.txt")
        (repo / "e").symlink_to(elsewhere)
    err = _error(lambda: create_workspace(plan, environ, SID))
    assert (err.exit_code, err.message) == (ExitCode.PROJECT, CHANGED)
    assert err.fix == "run again when nothing writes to the project"
    leftovers = TRACKER.teardown()
    assert leftovers == []
    assert not (Path(environ["XDG_DATA_HOME"]) / "projectfence" / "sessions" / SID).exists()


def test_a_file_swapped_between_the_two_passes_stops_the_copy(
    tmp_path: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-WS-011 (part)
    repo = _simple(tmp_path)
    plan = _plan(repo)
    real = copy_module._stat_files

    def then_swap(root: Path, decisions: list[object]) -> dict[str, os.stat_result]:
        result = real(root, decisions)  # type: ignore[arg-type]
        (repo / "a.new").write_bytes(MARKER)  # made first, so it cannot reuse the old inode
        (repo / "a.new").replace(repo / "a.txt")
        return result

    monkeypatch.setattr(copy_module, "_stat_files", then_swap)
    assert _error(lambda: create_workspace(plan, environ, SID)).message == CHANGED


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads anything")
def test_an_unreadable_file_stops_the_copy_and_is_named(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: NFR-USE-001 (part)
    repo = _simple(tmp_path)
    plan = _plan(repo)
    (repo / "d" / "x.txt").chmod(0)
    try:
        err = _error(lambda: create_workspace(plan, environ, SID))
    finally:
        (repo / "d" / "x.txt").chmod(0o644)
    assert (err.exit_code, err.message) == (
        ExitCode.PROJECT,
        "cannot read d/x.txt (Permission denied)",
    )
    assert err.fix == "make it readable, or exclude it in .projectfence.yaml"


def test_a_write_failure_is_exit_5(
    tmp_path: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: CLI_SPEC § 2 (exit 5)
    repo = _simple(tmp_path)
    plan = _plan(repo)

    def full(fd: int, data: bytes) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(copy_module, "write_all", full)
    err = _error(lambda: create_workspace(plan, environ, SID))
    assert err.exit_code == ExitCode.ENVIRONMENT
    assert err.message == "could not write the workspace (No space left on device)"
    assert err.fix.startswith("free space, or check that you can write to ")


# --- The session folder and the tracker -----------------------------------------------------------


def test_a_failed_copy_leaves_nothing_after_teardown_and_a_kept_one_stays(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: NFR-REL-001 (part), FR-WS-002
    repo = _simple(tmp_path)
    ws = create_workspace(_plan(repo), environ, SID)
    ws.handle.release()  # the sandbox has started: the workspace must stay
    assert TRACKER.teardown() == []
    assert (ws.path / "a.txt").is_file()


def test_an_existing_session_folder_is_never_removed(
    tmp_path: Path, environ: dict[str, str]
) -> None:
    # Covers: NFR-REL-004 (part)
    sessions = Path(environ["XDG_DATA_HOME"]) / "projectfence" / "sessions"
    (sessions / SID / "workspace").mkdir(parents=True)
    (sessions / SID / "workspace" / "agent-work.txt").write_text("keep me\n")
    err = _error(lambda: create_session_folder(environ, SID))
    assert err.exit_code == ExitCode.ENVIRONMENT
    assert TRACKER.pending() == []
    TRACKER.teardown()
    assert (sessions / SID / "workspace" / "agent-work.txt").read_text() == "keep me\n"


@pytest.mark.parametrize("bad", ["", "ABC123", "abc12", "abc1234", "../x12", "abc/12"])
def test_session_ids_are_checked(environ: dict[str, str], bad: str) -> None:
    # Covers: FR-WS-002 (helper)
    with pytest.raises(ValueError):
        create_session_folder(environ, bad)
    assert TRACKER.pending() == []


def test_malformed_fingerprints_are_refused(tmp_path: Path) -> None:
    # Covers: FR-WS-008 (helper)
    for text in (
        '{"version": 2, "files": []}',
        '{"version": 1, "files": [{"path": "a", "type": "fifo"}]}',
        '{"version": 1, "files": [{"path": "a", "type": "file", "mode": 420, "sha256": "x"}]}',
        '{"version": 1, "files": [{"path": "a", "type": "symlink"}]}',
        "[]",
    ):
        (tmp_path / "fingerprints").write_text(text)
        with pytest.raises(ValueError):
            read_fingerprints(tmp_path)


def test_files_module_reads_link_targets_without_following_parents(tmp_path: Path) -> None:
    # Covers: FR-WS-005 (helper)
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "l").symlink_to("target")
    (tmp_path / "via").symlink_to("real")
    assert files_module.read_link(tmp_path, "real/l") == "target"
    with pytest.raises(OSError):
        files_module.read_link(tmp_path, "via/l")
    (tmp_path / "plain").write_text("x")
    with pytest.raises(OSError):
        files_module.read_link(tmp_path, "plain")
