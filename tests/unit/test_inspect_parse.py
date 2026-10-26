"""T2.5: parsing git's output (captured from git 2.43.0; no git runs here)."""

from pathlib import Path

import pytest

from projectfence.errors import ExitCode, ProjectFenceError
from projectfence.project.inspect import (
    ProjectWarning,
    WarningKind,
    _check_path,
    _outside,
    parse_lfs,
    parse_others,
    parse_stage,
    split_nul,
)
from support.repos import BAD_UTF8_NAME, NEWLINE_NAME

CAPTURED = Path(__file__).resolve().parents[1] / "fixtures" / "captured" / "git-2.43.0"


def _read(name: str) -> bytes:
    return (CAPTURED / f"{name}.out").read_bytes()


def test_stage_output_gives_modes_and_finds_the_submodule() -> None:
    # Covers: FR-WS-010 (part), FR-WS-003 (helper)
    modes = parse_stage(_read("ls-files-stage"))
    assert modes["sub"] == "160000"
    assert modes["link_out"] == "120000"
    assert modes["a.txt"] == "100644"
    assert NEWLINE_NAME in modes and BAD_UTF8_NAME in modes
    assert not any(path.startswith("sub/") for path in modes)


def test_recursive_stage_output_lists_the_submodule_files() -> None:
    # Covers: FR-WS-010 (part)
    modes = parse_stage(_read("ls-files-stage-recurse"))
    assert modes["sub/lib.py"] == "100644"
    assert "sub" not in modes


def test_others_output_separates_files_from_nested_repositories() -> None:
    # Covers: FR-WS-010 (part), FR-WS-003 (helper)
    assert parse_others(_read("ls-files-others")) == (["untracked.txt"], ["tools/other"])
    assert parse_others(_read("ls-files-ignored")) == (["app.log", "build/out.o"], ["vendor/dep"])


def test_check_attr_output_finds_lfs_files() -> None:
    # Covers: FR-WS-010 (part)
    assert parse_lfs(_read("check-attr-filter")) == {"big.bin"}


def test_status_output_is_not_empty_when_something_is_uncommitted() -> None:
    # Covers: FR-WS-009 (helper)
    assert split_nul(_read("status"))


@pytest.mark.parametrize(
    "data",
    [
        b"a.txt",  # not NUL-terminated
        b"100644 abc 0 a.txt\0",  # no tab
        b"100644 abc\ta.txt\0",  # too few fields
        b"mode abc 0\ta.txt\0",  # mode not a number
        b"100644 abc 0\t../x\0",
        b"100644 abc 0\t/etc/passwd\0",
        b"100644 abc 0\t.git/config\0",
        b"100644 abc 0\ta//b\0",
    ],
)
def test_malformed_stage_output_fails_closed(data: bytes) -> None:
    # Covers: FR-WS-001 (helper)
    with pytest.raises(ProjectFenceError) as caught:
        parse_stage(data)
    assert caught.value.exit_code == ExitCode.PROJECT


def test_malformed_others_and_attr_output_fail_closed() -> None:
    # Covers: FR-WS-001 (helper)
    for bad in (b"x/../y\0", b"./a\0", b"/\0", b"sub/.git/\0"):
        with pytest.raises(ProjectFenceError):
            parse_others(bad)
    with pytest.raises(ProjectFenceError):
        parse_lfs(b"a\0filter\0")


@pytest.mark.parametrize("path", ["a", "a/b", ".github/x", "x/.gitignore", ".GIT/x", "a b"])
def test_ordinary_paths_pass(path: str) -> None:
    # Covers: FR-WS-003 (helper)
    assert _check_path(path) == path


@pytest.mark.parametrize(
    ("path", "target", "outside"),
    [
        ("l", "/etc/passwd", True),  # absolute: points at the host from the workspace
        ("l", "../x", True),
        ("d/l", "../../x", True),
        ("d/l", "../a.txt", False),
        ("l", "../root/a.txt", True),  # back in only under this root's name
        ("l", "a/../../x", True),
        ("l", "a.txt", False),
        ("l", "missing", False),
    ],
)
def test_symlink_targets_are_judged_without_trusting_the_root_name(
    tmp_path: Path, path: str, target: str, outside: bool
) -> None:
    # Covers: FR-WS-005 (part), FR-WS-010 (part), TH-14 (part)
    root = tmp_path / "root"
    (root / "d").mkdir(parents=True)
    (root / path).symlink_to(target)
    assert _outside(root, path, target) is outside


def test_a_chain_of_links_that_leaves_the_project_counts_as_outside(tmp_path: Path) -> None:
    # Covers: FR-WS-005 (part), TH-14 (part)
    root = tmp_path / "root"
    root.mkdir()
    (root / "hop").symlink_to(tmp_path)  # absolute, itself reported
    (root / "l").symlink_to("hop/secret")  # looks inside as text
    assert _outside(root, "l", "hop/secret")


def test_warning_texts_follow_the_session_spec() -> None:
    # Covers: FR-WS-009, FR-WS-010 (part)
    assert (
        ProjectWarning(WarningKind.LFS, count=2).text == "2 Git LFS files are copied as checked out"
    )
    assert ProjectWarning(WarningKind.SUBMODULE_EMPTY, "lib").text == (
        "submodule lib is not checked out; nothing of it is copied"
    )
