"""T2.4: ``projectfence init`` (real git, temporary repositories)."""

import hashlib
import os
import stat
from dataclasses import replace
from pathlib import Path

import pytest

import projectfence.system.files as files_module
import projectfence.system.git as git_module
from projectfence.cli import main
from projectfence.errors import ExitCode
from projectfence.policy import DEFAULT_TEXT, FILE_NAME, Policy, load, parse
from projectfence.system.git import git

GOLDEN_OUT = (
    "created .projectfence.yaml\n"
    "Review the file, then commit it so the rules travel with the project.\n"
)
GOLDEN_EXISTS = (
    "error: .projectfence.yaml already exists\n  fix: edit the existing file, or delete it first\n"
)
GOLDEN_NOT_A_REPO = (
    "error: the current folder is not inside a git repository\n"
    "  fix: run the command inside your project's git repository, "
    "or create one with 'git init'\n"
)
GOLDEN_OWNED_BY_ANOTHER_USER = (
    "error: the git repository here belongs to another user, and git refuses to read it\n"
    "  fix: run ProjectFence as the user who owns the repository "
    "(ProjectFence does not use git's safe.directory setting)\n"
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(["init", "-q"], cwd=path)
    return path


def _init(
    where: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> tuple[int, str, str]:
    monkeypatch.chdir(where)
    code = main(["init"])
    out, err = capsys.readouterr()
    return code, out, err


# --- Creating the file ----------------------------------------------------------------------------


def test_init_creates_the_default_file_with_golden_output(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-001, CLI_SPEC § 3.1
    assert _init(repo, monkeypatch, capsys) == (ExitCode.OK, GOLDEN_OUT, "")
    assert (repo / FILE_NAME).read_text(encoding="utf-8") == DEFAULT_TEXT
    digest = hashlib.sha256(DEFAULT_TEXT.encode("utf-8")).hexdigest()
    assert load(repo) == replace(Policy(), source="file", digest=digest)


def test_the_written_file_holds_exactly_the_default_policy() -> None:
    # Covers: FR-POL-001, FR-POL-003 (part)
    policy = parse(DEFAULT_TEXT, host_cpus=4, host_top="home")
    assert policy == replace(Policy(), source="file")
    assert policy.exclude == (".env", ".env.*", "*.pem", "*.key", "secrets/")
    assert policy.allow == ()
    assert "\t" not in DEFAULT_TEXT and DEFAULT_TEXT.isascii()


def test_init_from_a_subfolder_writes_to_the_project_root(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-001, FR-WS-001 (part)
    deep = repo / "src" / "app"
    deep.mkdir(parents=True)
    code, out, err = _init(deep, monkeypatch, capsys)
    assert (code, err) == (ExitCode.OK, "")
    assert out.splitlines()[0] == "created ../../.projectfence.yaml"
    assert (repo / FILE_NAME).is_file()
    assert not (deep / FILE_NAME).exists()


def test_the_new_file_is_an_ordinary_file_that_follows_the_umask(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-001 (helper)
    old = os.umask(0o027)
    try:
        assert _init(repo, monkeypatch, capsys)[0] == ExitCode.OK
    finally:
        os.umask(old)
    assert stat.S_IMODE((repo / FILE_NAME).stat().st_mode) == 0o640


# --- Never overwriting ----------------------------------------------------------------------------


def test_an_existing_file_is_refused_and_left_untouched(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-002, CLI_SPEC § 3.1
    policy = repo / FILE_NAME
    policy.write_bytes(b"version: 1\nexclude: []\n")
    os.utime(policy, ns=(1_000_000_000, 1_000_000_000))
    before = policy.stat()
    assert _init(repo, monkeypatch, capsys) == (ExitCode.REFUSED, "", GOLDEN_EXISTS)
    after = policy.stat()
    assert policy.read_bytes() == b"version: 1\nexclude: []\n"
    assert (after.st_ino, after.st_mtime_ns, after.st_mode) == (
        before.st_ino,
        before.st_mtime_ns,
        before.st_mode,
    )


def test_an_empty_existing_file_is_still_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-002
    (repo / FILE_NAME).write_bytes(b"")
    assert _init(repo, monkeypatch, capsys) == (ExitCode.REFUSED, "", GOLDEN_EXISTS)
    assert (repo / FILE_NAME).read_bytes() == b""


@pytest.mark.parametrize("dangling", [False, True])
def test_a_symlink_in_place_is_refused_and_never_followed(
    repo: Path,
    tmp_path: Path,
    dangling: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: FR-POL-002
    target = tmp_path / "outside.txt"
    if not dangling:
        target.write_bytes(b"keep")
    (repo / FILE_NAME).symlink_to(target)
    assert _init(repo, monkeypatch, capsys) == (ExitCode.REFUSED, "", GOLDEN_EXISTS)
    assert (repo / FILE_NAME).is_symlink()
    if dangling:
        assert not target.exists()
    else:
        assert target.read_bytes() == b"keep"


def test_a_folder_in_place_is_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-002
    (repo / FILE_NAME).mkdir()
    assert _init(repo, monkeypatch, capsys) == (ExitCode.REFUSED, "", GOLDEN_EXISTS)
    assert list((repo / FILE_NAME).iterdir()) == []


# --- Where the project is -------------------------------------------------------------------------


def test_outside_any_repository_is_exit_4_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-WS-001 (part), CLI_SPEC § 1
    folder = tmp_path / "plain"
    folder.mkdir()
    assert _init(folder, monkeypatch, capsys) == (ExitCode.PROJECT, "", GOLDEN_NOT_A_REPO)
    assert list(folder.iterdir()) == []


def test_a_repository_owned_by_another_user_says_so_and_writes_nothing(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-WS-001 (part), CLI_SPEC § 1
    # Real git takes its "dubious ownership" path, as for a folder that another user owns. Without
    # its own message this read as "not inside a git repository" (T2.4 follow-up).
    monkeypatch.setitem(git_module.HARDENED_ENV, "GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    sub = repo / "sub"
    sub.mkdir()
    assert _init(sub, monkeypatch, capsys) == (
        ExitCode.PROJECT,
        "",
        GOLDEN_OWNED_BY_ANOTHER_USER,
    )
    assert list(sub.iterdir()) == []
    assert not (repo / FILE_NAME).exists()


def test_inside_the_git_folder_or_a_bare_repository_is_exit_4(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-WS-001 (part)
    assert _init(repo / ".git", monkeypatch, capsys) == (ExitCode.PROJECT, "", GOLDEN_NOT_A_REPO)
    bare = tmp_path / "bare.git"
    bare.mkdir()
    git(["init", "-q", "--bare"], cwd=bare)
    assert _init(bare, monkeypatch, capsys) == (ExitCode.PROJECT, "", GOLDEN_NOT_A_REPO)
    assert not (repo / ".git" / FILE_NAME).exists()
    assert not (bare / FILE_NAME).exists()


def test_a_work_tree_set_elsewhere_by_the_repository_is_refused(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-WS-001 (part)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    git(["config", "core.worktree", str(elsewhere)], cwd=repo)
    assert _init(repo, monkeypatch, capsys) == (ExitCode.PROJECT, "", GOLDEN_NOT_A_REPO)
    assert not (elsewhere / FILE_NAME).exists()
    assert not (repo / FILE_NAME).exists()


def test_a_deleted_current_folder_is_exit_4(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (exit 4)
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    assert main(["init"]) == ExitCode.PROJECT
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith("error: the current folder cannot be read")


# --- Failing to write -----------------------------------------------------------------------------


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores folder permissions")
def test_an_unwritable_project_folder_is_exit_4_without_the_path(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1 (two-line messages), NFR-USE-001 (part)
    repo.chmod(0o555)
    try:
        code, out, err = _init(repo, monkeypatch, capsys)
    finally:
        repo.chmod(0o755)
    assert (code, out) == (ExitCode.PROJECT, "")
    assert err == (
        "error: could not create .projectfence.yaml (Permission denied)\n"
        "  fix: check that you can write to the project folder\n"
    )
    assert not (repo / FILE_NAME).exists()


def test_a_failed_write_removes_the_half_written_file(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-001 (helper)
    def broken(fd: int, data: bytes) -> None:
        os.write(fd, data[:10])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(files_module, "write_all", broken)
    code, out, err = _init(repo, monkeypatch, capsys)
    assert (code, out) == (ExitCode.PROJECT, "")
    assert err.startswith("error: could not create .projectfence.yaml (No space left on device)")
    assert not (repo / FILE_NAME).exists()


def test_cleanup_never_removes_a_file_that_replaced_ours(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-002 (helper)
    def swapped(fd: int, data: bytes) -> None:
        (repo / FILE_NAME).unlink()
        (repo / FILE_NAME).write_bytes(b"someone else's")
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(files_module, "write_all", swapped)
    assert _init(repo, monkeypatch, capsys)[0] == ExitCode.PROJECT
    assert (repo / FILE_NAME).read_bytes() == b"someone else's"
