"""T2.5: the project inspector on builder-made repositories (real git)."""

import os
from pathlib import Path

import pytest

from projectfence.errors import ExitCode, ProjectFenceError
from projectfence.project import Kind, Origin, Project, WarningKind, find_root, inspect
from projectfence.system.git import git
from support.repos import (
    SAMPLE_IGNORED,
    SAMPLE_ITEMS,
    SAMPLE_WARNINGS,
    build_sample,
    commit,
    new_repo,
)


def _rows(project: Project) -> list[tuple[str, str, str, bool, bool]]:
    return [(i.path, i.origin.value, i.kind.value, i.outside, i.lfs) for i in project.items]


def _texts(project: Project) -> list[str]:
    return [w.text for w in project.warnings()]


@pytest.fixture
def sample(tmp_path: Path) -> Path:
    return build_sample(tmp_path)


def test_the_sample_repository_gives_the_exact_lists_and_warnings(sample: Path) -> None:
    # Covers: FR-WS-009, FR-WS-010, FR-WS-003 (part), FR-WS-005 (part), TH-14 (part)
    project = inspect(sample)
    assert project.root == sample
    assert _rows(project) == SAMPLE_ITEMS
    assert list(project.ignored) == SAMPLE_IGNORED
    assert project.submodules == ("sub",)
    assert project.nested == ("tools/other",)
    assert project.ignored_nested == ("vendor/dep",)
    assert project.uncommitted
    assert _texts(project) == SAMPLE_WARNINGS


def test_symlink_targets_are_read_not_followed(sample: Path) -> None:
    # Covers: FR-WS-005 (part)
    targets = {i.path: i.target for i in inspect(sample).items if i.kind is Kind.SYMLINK}
    assert targets["link_out"] == "../outside"
    assert targets["link_dangling"] == "missing.txt"


def test_a_clean_repository_has_no_warnings(tmp_path: Path) -> None:
    # Covers: FR-WS-009
    repo = new_repo(tmp_path / "clean")
    (repo / "a.txt").write_text("a\n")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    project = inspect(repo)
    assert not project.uncommitted
    assert project.warnings() == ()
    assert _rows(project) == [("a.txt", "tracked", "file", False, False)]


@pytest.mark.parametrize("change", ["untracked", "modified", "staged"])
def test_each_kind_of_uncommitted_change_is_warned(tmp_path: Path, change: str) -> None:
    # Covers: FR-WS-009
    repo = new_repo(tmp_path / "r")
    (repo / "a.txt").write_text("a\n")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    if change == "untracked":
        (repo / "new.txt").write_text("n\n")
    else:
        (repo / "a.txt").write_text("changed\n")
        if change == "staged":
            git(["add", "a.txt"], cwd=repo)
    project = inspect(repo)
    assert project.uncommitted
    assert project.warnings()[0].kind is WarningKind.UNCOMMITTED


def test_a_repository_without_commits_or_files_works(tmp_path: Path) -> None:
    # Covers: FR-WS-001 (part)
    project = inspect(new_repo(tmp_path / "empty"))
    assert project.items == () and project.warnings() == ()


def test_a_submodule_that_is_not_checked_out_is_named(sample: Path) -> None:
    # Covers: FR-WS-010 (part)
    git(["submodule", "deinit", "-q", "-f", "sub"], cwd=sample)
    project = inspect(sample)
    assert not any(i.origin is Origin.SUBMODULE for i in project.items)
    assert "submodule sub is not checked out; nothing of it is copied" in _texts(project)
    assert "submodule sub is copied read-only" not in _texts(project)


def test_a_path_below_a_symlinked_folder_is_missing_not_followed(tmp_path: Path) -> None:
    # Covers: FR-WS-005 (part), TH-14 (part)
    repo = new_repo(tmp_path / "r")
    (repo / "d").mkdir()
    (repo / "d" / "x.txt").write_text("x\n")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "x.txt").write_text("host file\n")
    (repo / "d" / "x.txt").unlink()
    (repo / "d").rmdir()
    (repo / "d").symlink_to(elsewhere)
    rows = {i.path: i.kind for i in inspect(repo).items}
    assert rows["d/x.txt"] is Kind.MISSING


def test_an_untracked_fifo_is_never_listed(tmp_path: Path) -> None:
    # Covers: FR-WS-010 (part)
    repo = new_repo(tmp_path / "r")
    os.mkfifo(repo / "fifo")
    assert inspect(repo).items == ()


def test_planted_repository_settings_run_nothing(sample: Path, tmp_path: Path) -> None:
    # Covers: FR-WS-009 (helper). Beyond SECURITY_MODEL § 4 item 7: the inspector itself runs no
    # program the repository's config names, not even a filter during status.
    marker = tmp_path / "PWNED"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch {marker}\n")
    script.chmod(0o755)
    for key in ("core.fsmonitor", "core.pager", "diff.external"):
        git(["config", key, str(script)], cwd=sample)
    for key in ("filter.lfs.process", "filter.lfs.clean", "filter.lfs.smudge"):
        git(["config", key, str(script)], cwd=sample)
    # Same size, new content: git cannot tell from stat alone and must run the clean filter.
    big = sample / "big.bin"
    big.write_text(big.read_text().replace("sha256:00", "sha256:11"))
    hooks = sample / ".git" / "hooks"
    for hook in ("post-index-change", "reference-transaction", "pre-commit"):
        (hooks / hook).write_text(f"#!/bin/sh\ntouch {marker}\n")
        (hooks / hook).chmod(0o755)
    inspect(sample)
    assert not marker.exists()


def test_a_folder_outside_any_repository_is_exit_4(tmp_path: Path) -> None:
    # Covers: FR-WS-001
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ProjectFenceError) as caught:
        find_root(plain)
    assert caught.value.exit_code == ExitCode.PROJECT


def test_find_root_returns_the_top_from_a_subfolder(sample: Path) -> None:
    # Covers: FR-WS-001
    assert find_root(sample / "dir") == sample


def test_inspecting_changes_nothing_in_the_project(sample: Path) -> None:
    # Covers: FR-WS-009 (helper). Promise 1: inspecting writes nothing, not even the git index.
    def snapshot() -> dict[str, tuple[int, bytes | str]]:
        out: dict[str, tuple[int, bytes | str]] = {}
        for path in sorted(sample.rglob("*")):
            info = path.lstat()
            if path.is_symlink():
                out[str(path)] = (info.st_mtime_ns, os.readlink(path))
            elif path.is_file():
                out[str(path)] = (info.st_mtime_ns, path.read_bytes())
            else:
                out[str(path)] = (info.st_mtime_ns, b"")
        return out

    os.utime(sample / ".git" / "index", ns=(1, 1))  # make any rewrite of the index visible
    before = snapshot()
    inspect(sample)
    assert snapshot() == before


def test_only_files_on_disk_count_as_lfs_files(tmp_path: Path) -> None:
    # Covers: FR-WS-010 (part)
    repo = new_repo(tmp_path / "r")
    (repo / ".gitattributes").write_text("*.bin filter=lfs\n")
    (repo / "gone.bin").write_text("pointer\n")
    (repo / "kept.bin").write_text("pointer\n")
    (repo / "link.bin").symlink_to("kept.bin")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    (repo / "gone.bin").unlink()
    project = inspect(repo)
    assert [i.path for i in project.items if i.lfs] == ["kept.bin"]
    assert "1 Git LFS file is copied as checked out" in _texts(project)
