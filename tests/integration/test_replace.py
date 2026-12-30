"""T7.1: ``replace`` on the approval screen and in ``check``, with real git (D68)."""

import io
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from projectfence.cli import approval as prompt
from projectfence.cli import check_command
from projectfence.policy import FILE_NAME, approval, load
from projectfence.project.inspect import inspect
from projectfence.system.git import git
from projectfence.workspace.replacements import bad_stand_ins
from support.repos import commit, new_repo

RLO = chr(0x202E)
POLICY = "version: 1\nreplace:\n  .env: .env.example\n"


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {"HOME": str(tmp_path / "home"), "XDG_DATA_HOME": str(tmp_path / "data")}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = new_repo(tmp_path / "project")
    (root / ".gitignore").write_text(".env\n")
    (root / ".env").write_text("KEY=fake-real-secret\n")
    (root / ".env.example").write_text("KEY=dummy\n")
    git(["add", "-A"], cwd=root)
    commit(root, "start")
    (root / FILE_NAME).write_text(POLICY)
    return root


def _approve(root: Path, environ: dict[str, str], answer: str) -> tuple[bool, str]:
    screen = _Terminal()
    done = prompt.approve(root, load(root), environ, stdin=_Terminal(answer), stderr=screen)
    return done, screen.getvalue()


def test_the_approval_screen_names_both_paths(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011, TH-23
    done, screen = _approve(repo, environ, "y\n")
    assert done
    assert "replaced files" in screen
    assert "    .env\n      content of: .env.example\n" in screen
    assert "nothing beyond the defaults" not in screen


def test_a_changed_stand_in_asks_again(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011, TH-23
    assert _approve(repo, environ, "y\n")[0]
    assert approval.is_approved(repo, load(repo), environ)
    (repo / FILE_NAME).write_text(POLICY.replace(".env.example", "secrets/prod.key"))
    done, screen = _approve(repo, environ, "n\n")
    assert not done
    assert "content of: secrets/prod.key" in screen


def test_the_screen_escapes_file_names(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-REV-007 (part), TH-23
    (repo / FILE_NAME).write_text(f'version: 1\nreplace:\n  "a{RLO}.key": "b{RLO}"\n')
    _, screen = _approve(repo, environ, "n\n")
    assert RLO not in screen
    assert "content of: b" in screen


def _check(repo: Path, environ: dict[str, str]) -> tuple[str, int]:
    rows, _ = check_command.project_checks(repo, environ, files=False)
    return check_command.render(rows), check_command.exit_code(rows)


def test_check_shows_the_replacements(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-006, FR-POL-007
    out, code = _check(repo, environ)
    assert code == 0
    assert "ok    replace   1 file\n        .env (content of .env.example)\n" in out
    assert "fake-real-secret" not in out


def test_check_without_replace_has_no_such_row(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-007
    (repo / FILE_NAME).write_text("version: 1\n")
    out, code = _check(repo, environ)
    assert code == 0
    assert not [line for line in out.splitlines() if line[6:].startswith("replace")]


def _ignored(root: Path) -> str:
    (root / ".gitignore").write_text(".env\nreal\n")
    (root / "real").write_text("x\n")
    return "real"


def _untracked(root: Path) -> str:
    (root / "new").write_text("x\n")
    return "new"


def _symlink(root: Path) -> str:
    (root / "link").symlink_to(".env")
    git(["add", "link"], cwd=root)
    return "link"


def _swapped_for_a_symlink(root: Path) -> str:
    (root / ".env.example").unlink()
    (root / ".env.example").symlink_to(".env")
    return ".env.example"


def _below_a_symlink(root: Path) -> str:
    (root / "conf").mkdir()
    (root / "conf/dev").write_text("x\n")
    git(["add", "conf"], cwd=root)
    (root / "conf").rename(root / "moved")
    (root / "conf").symlink_to("moved")
    return "conf/dev"


def _fifo(root: Path) -> str:
    (root / ".env.example").unlink()
    os.mkfifo(root / ".env.example")
    return ".env.example"


def _deleted(root: Path) -> str:
    (root / ".env.example").unlink()
    return ".env.example"


def _folder(root: Path) -> str:
    (root / "dir").mkdir()
    (root / "dir/a").write_text("x\n")
    git(["add", "dir"], cwd=root)
    return "dir"


def _submodule(root: Path) -> str:
    source = new_repo(root.parent / "sub-source")
    (source / "dev").write_text("x\n")
    git(["add", "-A"], cwd=source)
    commit(source, "sub")
    add = ["submodule", "--quiet", "add", str(source), "sub"]
    git(["-c", "protocol.file.allow=always", *add], cwd=root)
    return "sub/dev"


@pytest.mark.parametrize(
    ("make", "reason"),
    [
        (_ignored, "git does not track it"),
        (_untracked, "git does not track it"),
        (lambda root: "nowhere", "git does not track it"),
        (_folder, "git does not track it"),
        (_symlink, "not a regular file"),
        (_swapped_for_a_symlink, "not a regular file"),
        (_fifo, "not a regular file"),
        (_below_a_symlink, "it is not there"),
        (_deleted, "it is not there"),
        (_submodule, "inside a submodule"),
    ],
)
def test_a_stand_in_must_be_a_regular_tracked_file(
    repo: Path, environ: dict[str, str], make: Callable[[Path], str], reason: str
) -> None:
    # Covers: FR-POL-005, TH-02 (part), TH-23
    source = make(repo)
    (repo / FILE_NAME).write_text(f"version: 1\nreplace:\n  .env: {source}\n")
    found = bad_stand_ins(inspect(repo), load(repo))
    assert len(found) == 1
    assert found[0].message.startswith(f"{source} cannot stand in for .env: ")
    assert reason in found[0].message
    out, code = _check(repo, environ)
    assert code == 3
    assert f"fail  replace   {source} cannot stand in" in out


def test_a_tracked_excluded_file_is_a_good_stand_in(repo: Path) -> None:
    # Covers: FR-POL-004
    # The default exclusions match .env.example too; naming it in ``replace`` is what allows it.
    assert load(repo).exclude[1] == ".env.*"
    assert bad_stand_ins(inspect(repo), load(repo)) == ()
