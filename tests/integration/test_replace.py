"""``replace`` with real git (D68, D69). T7.1: the approval screen and ``check``. T7.2: the copy,
the baseline and the change set."""

import io
import os
import stat
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from projectfence.cli import approval as prompt
from projectfence.cli import check_command
from projectfence.errors import Category, ProjectFenceError
from projectfence.policy import FILE_NAME, PolicyError, approval, load
from projectfence.project.inspect import inspect
from projectfence.system import files as files_mod
from projectfence.system.git import git
from projectfence.system.tracker import TRACKER
from projectfence.workspace import baseline_git, create_workspace, make_plan
from projectfence.workspace import copy as copy_mod
from projectfence.workspace.replacements import bad_stand_ins, require_stand_ins
from support.repos import commit, new_repo
from support.workspaces import Session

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


# --- T7.2: the workspace --------------------------------------------------------------------------

REAL = b"fake-real-secret"


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


@pytest.fixture
def session(repo: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Session:
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    return Session(repo, environ, load(repo))


def _copy(repo: Path, environ: dict[str, str]) -> Path:
    policy = load(repo)
    return create_workspace(make_plan(inspect(repo), policy), environ, "abc123").path


def test_the_sandbox_gets_the_stand_in_and_never_the_real_file(
    session: Session, tmp_path: Path
) -> None:
    # Covers: FR-WS-012, FR-WS-011, FR-POL-003, TH-02
    assert (session.ws / ".env").read_text() == "KEY=dummy\n"
    assert not (session.ws / ".env.example").exists()  # still excluded under its own name
    inside = [path for path in session.dir.rglob("*") if path.is_file()]
    assert len(inside) > 10  # control: the baseline and the agent's repository are in here
    assert not [path for path in inside if REAL in path.read_bytes()]
    for git_dir in (session.dir / "baseline", session.ws / ".git"):
        every = ["cat-file", "--batch-all-objects", "--batch"]
        objects = git(every, cwd=session.dir, git_dir=git_dir).stdout
        assert b"KEY=dummy" in objects and REAL not in objects


def test_the_real_file_is_never_opened(
    repo: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-WS-012, TH-02
    opened: list[str] = []
    real_open = files_mod.open_regular

    def spy(root: Path, path: str) -> int:
        opened.append(path)
        return real_open(root, path)

    monkeypatch.setattr(copy_mod, "open_regular", spy)
    _copy(repo, environ)
    assert ".env.example" in opened and ".env" not in opened


def test_it_is_made_without_a_real_file_and_in_new_folders(
    repo: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-012
    (repo / ".env").unlink()
    (repo / ".env.example").chmod(0o755)
    text = 'version: 1\nreplace: {".env": ".env.example", "new/deep/x.key": ".env.example"}\n'
    (repo / FILE_NAME).write_text(text)
    workspace = _copy(repo, environ)
    for name in (".env", "new/deep/x.key"):
        assert (workspace / name).read_text() == "KEY=dummy\n"
        assert stat.S_IMODE((workspace / name).stat().st_mode) == 0o755
    assert not (repo / ".env").exists() and not (repo / "new").exists()


def test_a_replacement_is_protected_and_is_not_a_change(session: Session) -> None:
    # Covers: FR-SBX-007 (part), FR-WS-012, FR-APP-002, TH-07 (part)
    plan = make_plan(inspect(session.root), load(session.root))
    assert plan.read_only() == (".env",)
    assert baseline_git(session.dir, ["show", "HEAD:.env"]).stdout == b"KEY=dummy\n"
    (session.ws / "new.txt").write_text("work\n")
    assert set(session.changes()) == {"new.txt"} and session.refusals() == {}
    (session.ws / ".env").write_text("KEY=changed\n")  # past the read-only mount
    assert set(session.refusals()) == {".env"}


def test_a_replacement_has_no_fingerprint(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-WS-012, FR-APP-003 (part)
    plan = make_plan(inspect(repo), load(repo))
    made = create_workspace(plan, environ, "abc123")
    assert [fp.path for fp in made.fingerprints] == [".gitignore"]


def test_a_hard_link_to_the_real_file_is_no_stand_in(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-WS-011, FR-WS-012, TH-02, TH-23
    (repo / ".env.example").unlink()
    os.link(repo / ".env", repo / ".env.example")
    with pytest.raises(ProjectFenceError, match="hard link") as caught:
        _copy(repo, environ)
    assert caught.value.category is Category.POLICY
    assert not (
        Path(environ["XDG_DATA_HOME"]) / "projectfence/sessions/abc123/workspace/.env"
    ).exists()


def test_a_stand_in_swapped_for_a_link_after_the_check_stops_the_copy(
    repo: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-WS-012, TH-02
    plan = make_plan(inspect(repo), load(repo))
    (repo / ".env.example").unlink()
    (repo / ".env.example").symlink_to(".env")
    with pytest.raises(ProjectFenceError, match="changed while it was copied"):
        create_workspace(plan, environ, "abc123")


@pytest.mark.parametrize("kind", ["file", "symlink"])
def test_a_parent_that_is_not_a_folder_is_refused(
    repo: Path, environ: dict[str, str], kind: str
) -> None:
    # Covers: FR-POL-005, FR-WS-005 (part)
    if kind == "file":
        (repo / "conf").write_text("x\n")
    else:
        (repo / "other").mkdir()
        (repo / "other/a").write_text("x\n")
        (repo / "conf").symlink_to("other")
    (repo / FILE_NAME).write_text("version: 1\nreplace:\n  conf/x.key: .env.example\n")
    found = bad_stand_ins(inspect(repo), load(repo))
    assert [bad.message for bad in found] == [
        "conf/x.key cannot be replaced: conf is not a folder in this project"
    ]
    with pytest.raises(ProjectFenceError, match="is not a folder in the copy") as caught:
        _copy(repo, environ)  # the copy holds on its own
    assert caught.value.category is Category.POLICY


def test_every_bad_entry_is_reported_with_exit_3(repo: Path) -> None:
    # Covers: FR-POL-005
    (repo / FILE_NAME).write_text("version: 1\nreplace:\n  .env: nowhere\n  b.key: .env\n")
    with pytest.raises(PolicyError) as caught:
        require_stand_ins(inspect(repo), load(repo))
    assert caught.value.category is Category.POLICY
    lines = [message for message, _ in caught.value.reports()]
    assert len(lines) == 2
    assert lines[0].startswith(f"{FILE_NAME}: replace[.env]: nowhere cannot stand in for .env")
