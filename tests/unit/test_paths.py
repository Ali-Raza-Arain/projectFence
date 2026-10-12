"""inside(root, path): the single containment check (T1.6)."""

import os
from pathlib import Path

import pytest

from projectfence.system.paths import inside


@pytest.fixture
def root(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    (project / "sub").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret").write_text("not for the sandbox\n")
    (tmp_path / "project2").mkdir()
    return project


@pytest.mark.parametrize(
    "path", ["", ".", "sub", "sub/", "./sub/new.txt", "new/deeper/file", "sub/../file"]
)
def test_ordinary_paths_are_inside(root: Path, path: str) -> None:
    # Covers: NFR-SEC-005
    assert inside(root, path)


@pytest.mark.parametrize(
    "path", ["..", "../outside/secret", "sub/../../outside", "sub/../..", "a/b/../../../x"]
)
def test_dot_dot_that_climbs_out_is_outside(root: Path, path: str) -> None:
    # Covers: NFR-SEC-005, TH-15 (helper)
    assert not inside(root, path)


def test_dot_dot_that_comes_back_is_inside(root: Path) -> None:
    # Covers: NFR-SEC-005
    assert inside(root, "sub/../../project/sub/x")


def test_absolute_paths_are_judged_by_where_they_point(root: Path) -> None:
    # Covers: NFR-SEC-005, TH-15 (helper)
    assert not inside(root, root.parent / "outside" / "secret")
    assert not inside(root, "/etc/passwd")
    assert not inside(root, "/")
    assert inside(root, root / "sub" / "x")
    assert inside(root, str(root))


def test_a_sibling_with_the_same_prefix_is_outside(root: Path) -> None:
    # Covers: NFR-SEC-005
    assert not inside(root, root.parent / "project2" / "f")
    assert not inside(root, "../project2/f")


@pytest.mark.parametrize(
    ("name", "target", "probe"),
    [
        ("out", "{outside}", "out"),
        ("out", "{outside}", "out/secret"),
        ("out", "{outside}", "out/not-yet/new-file"),
        ("rel", "../outside", "rel/secret"),
        ("sub/up", "../..", "sub/up/outside/secret"),
        ("dangling", "{outside}/missing", "dangling"),
    ],
)
def test_a_symlink_that_leads_out_is_outside(
    root: Path, name: str, target: str, probe: str
) -> None:
    # Covers: NFR-SEC-005, TH-15 (helper)
    (root / name).symlink_to(target.format(outside=root.parent / "outside"))
    assert not inside(root, probe)


def test_a_chain_of_symlinks_is_followed_to_the_end(root: Path) -> None:
    # Covers: NFR-SEC-005
    (root / "a").symlink_to("b")
    (root / "b").symlink_to(root.parent / "outside")
    assert not inside(root, "a/secret")


@pytest.mark.parametrize(("target", "probe"), [("sub", "in/x"), ("sub/missing", "in")])
def test_a_symlink_that_stays_in_is_inside(root: Path, target: str, probe: str) -> None:
    # Covers: NFR-SEC-005
    (root / "in").symlink_to(target)
    assert inside(root, probe)


def test_a_symlinked_root_is_resolved_too(root: Path) -> None:
    # Covers: NFR-SEC-005
    link = root.parent / "link-to-project"
    link.symlink_to(root)
    assert inside(link, "sub/x")
    assert inside(link, root / "sub" / "x")
    assert inside(root, link / "sub")
    assert not inside(link, "../outside")


def test_a_symlink_loop_does_not_hang(root: Path) -> None:
    # Covers: NFR-SEC-005
    (root / "l1").symlink_to("l2")
    (root / "l2").symlink_to("l1")
    inside(root, "l1/x")  # the kernel refuses to open it anyway (ELOOP)
    assert not inside(root, "l1/../../outside")


def test_a_relative_root_is_taken_from_the_current_folder(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-005
    monkeypatch.chdir(root.parent)
    assert inside("project", "sub")
    assert not inside("project", "../outside")
    assert not inside("project", os.path.join("..", "project2"))


def test_a_nul_character_is_refused(root: Path) -> None:
    # Covers: NFR-SEC-005
    with pytest.raises(ValueError):
        inside(root, "a" + chr(0) + "b")
