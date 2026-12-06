"""T5.1: the change set builder, with real git and hostile workspaces built by fixtures."""

import os
import shutil
import socket
import stat
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from projectfence.changes import (
    Change,
    ChangeKind,
    ChangeSet,
    Refused,
    change_set,
    patch,
    write_session_policy,
)
from projectfence.errors import ProjectFenceError
from projectfence.policy import FILE_NAME, Policy
from projectfence.project import inspect
from projectfence.system.git import git
from projectfence.system.tracker import TRACKER
from projectfence.workspace import create_repositories, create_workspace, make_plan
from support.repos import IDENTITY, build_sample, commit, new_repo


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


class Session:
    """A prepared session: the project, the session folder and the workspace."""

    def __init__(self, root: Path, tmp_path: Path, policy: Policy | None = None) -> None:
        environ = {"XDG_DATA_HOME": str(tmp_path / "data"), "HOME": str(tmp_path / "home")}
        policy = policy or Policy()
        plan = make_plan(inspect(root), policy)
        made = create_workspace(plan, environ, "abc123")
        create_repositories(made.session_dir)
        write_session_policy(made.session_dir, policy, plan.project.submodules)
        self.root, self.dir, self.ws = root, made.session_dir, made.path

    def build(self) -> ChangeSet:
        return change_set(self.dir, self.root)

    def changes(self) -> dict[str, Change]:
        return {change.path: change for change in self.build().changes}

    def refusals(self) -> dict[str, Refused]:
        return {refusal.path: refusal.reason for refusal in self.build().refusals}

    def agent_git(self, args: list[str], cwd: Path | None = None) -> None:
        git([*IDENTITY, *args], cwd=cwd or self.ws)


def _project(tmp_path: Path) -> Path:
    repo = new_repo(tmp_path / "orig")
    (repo / "src").mkdir()
    (repo / "src/app.py").write_text("".join(f"line {i}\n" for i in range(20)))
    (repo / "a.txt").write_text("one\ntwo\n")
    (repo / "gone.txt").write_text("bye\n")
    (repo / "run.sh").write_text("#!/bin/sh\n")
    (repo / "logo.bin").write_bytes(b"\0\1\2")
    (repo / "link").symlink_to("a.txt")
    (repo / ".gitignore").write_text("out/\n*.log\n")
    git(["add", "-A"], cwd=repo)
    commit(repo, "start")
    return repo


@pytest.fixture
def session(tmp_path: Path) -> Session:
    return Session(_project(tmp_path), tmp_path)


def _snapshot(root: Path) -> dict[str, tuple[int, int, bytes]]:
    """Mode, modification time and content of everything below ``root``."""
    found = {}
    for folder, dirs, files in os.walk(root):
        for name in [*dirs, *files]:
            path = Path(folder, name)
            info = path.lstat()
            if path.is_symlink():
                data = os.fsencode(os.readlink(path))
            else:
                data = path.read_bytes() if path.is_file() else b""
            found[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, data)
    return found


# --- What is found --------------------------------------------------------------------------------


def test_nothing_changed(session: Session) -> None:
    # Covers: FR-REV-001
    built = session.build()
    assert (built.changes, built.refusals, built.ignored) == ((), (), ())
    assert patch(session.dir, built.tree) == b""


def test_every_kind_of_change_is_classified(session: Session) -> None:
    # Covers: FR-REV-001, FR-REV-002
    ws = session.ws
    (ws / "a.txt").write_text("one\n2\nthree\n")
    (ws / "new.txt").write_text("x\ny\n")
    (ws / "gone.txt").unlink()
    (ws / "src/app.py").rename(ws / "src/main.py")
    (ws / "run.sh").chmod(0o755)
    (ws / "logo.bin").write_bytes(b"\0" * 10)
    (ws / "link").unlink()
    (ws / "link").symlink_to("new.txt")
    built = session.build()
    assert built.changes == (
        Change("a.txt", ChangeKind.CHANGED, None, "100644", "100644", 2, 1, size=12),
        Change("gone.txt", ChangeKind.DELETED, None, "100644", None, 0, 1, size=4),
        Change(
            "link", ChangeKind.CHANGED, None, "120000", "120000", 1, 1, size=7, target="new.txt"
        ),
        Change("logo.bin", ChangeKind.CHANGED, None, "100644", "100644", binary=True, size=10),
        Change("new.txt", ChangeKind.ADDED, None, None, "100644", 2, 0, size=4),
        Change("run.sh", ChangeKind.CHANGED, None, "100644", "100755", size=10),
        Change("src/main.py", ChangeKind.RENAMED, "src/app.py", "100644", "100644", size=150),
    )
    assert [c.path for c in built.changes if c.mode_changed] == ["run.sh"]
    assert built.refusals == ()
    assert (built.lines_added, built.lines_deleted) == (5, 3)


def test_committed_and_uncommitted_work_both_count(session: Session) -> None:
    # Covers: FR-REV-001
    (session.ws / "a.txt").write_text("committed\n")
    (session.ws / "c.txt").write_text("c\n")
    session.agent_git(["add", "-A"])
    session.agent_git(["commit", "-q", "-m", "work"])
    (session.ws / "u.txt").write_text("u\n")
    assert set(session.changes()) == {"a.txt", "c.txt", "u.txt"}
    shutil.rmtree(session.ws / ".git")  # the agent's repository is never needed
    assert set(session.changes()) == {"a.txt", "c.txt", "u.txt"}


def test_a_file_a_folder_and_a_link_can_replace_each_other(session: Session) -> None:
    # Covers: FR-REV-001
    ws = session.ws
    (ws / "a.txt").unlink()
    (ws / "a.txt").mkdir()
    (ws / "a.txt/inner").write_text("i\n")
    shutil.rmtree(ws / "src")
    (ws / "src").symlink_to("a.txt")
    kinds = {path: change.kind for path, change in session.changes().items()}
    assert kinds == {
        "a.txt": ChangeKind.DELETED,
        "a.txt/inner": ChangeKind.ADDED,
        "src": ChangeKind.ADDED,
        "src/app.py": ChangeKind.DELETED,
    }


def test_odd_file_names(session: Session) -> None:
    # Covers: TH-16, NFR-SEC-005
    names = ["-rf", "$(touch x)", "a\nb", "t\tb", ":(top)*", "é", os.fsdecode(b"\xff\xfe"), '"q"']
    for name in names:
        (session.ws / name).write_text("x\n")
    built = session.build()
    assert {change.path for change in built.changes} == set(names)
    assert built.refusals == ()


def test_the_patch_gives_exactly_the_workspace(session: Session, tmp_path: Path) -> None:
    # Covers: FR-REV-001
    ws = session.ws
    (ws / "a.txt").write_text("esc \x1b[31m\n")
    (ws / "src/app.py").rename(ws / "moved.py")
    (ws / "run.sh").chmod(0o755)
    (ws / "logo.bin").write_bytes(bytes(range(256)))
    (ws / "new link").symlink_to("a.txt")
    data = patch(session.dir, session.build().tree)
    assert b"rename from" not in data
    copy = tmp_path / "copy"
    shutil.copytree(session.root, copy, symlinks=True)
    git(["apply", "-"], cwd=copy, input=data)
    shutil.rmtree(copy / ".git")
    shutil.rmtree(ws / ".git")

    def content(root: Path) -> dict[str, tuple[int, bytes]]:
        found = _snapshot(root).items()  # git does not track folders
        return {p: (m & 0o170100, d) for p, (m, _, d) in found if not stat.S_ISDIR(m)}

    assert content(copy) == content(ws)


def test_the_patch_is_what_was_reviewed_not_what_is_there_later(session: Session) -> None:
    # Covers: FR-APP-001
    (session.ws / "a.txt").write_text("reviewed\n")
    tree = session.build().tree
    (session.ws / "a.txt").write_text("swapped\n")
    data = patch(session.dir, tree)
    assert b"+reviewed" in data and b"swapped" not in data


def test_building_changes_nothing(session: Session) -> None:
    # Covers: FR-REV-003
    (session.ws / "a.txt").write_text("x\n")
    (session.ws / "out").mkdir()
    (session.ws / "out/o").write_text("o\n")
    before = _snapshot(session.ws), _snapshot(session.root), sorted(os.listdir(session.dir))
    patch(session.dir, session.build().tree)
    assert before == (
        _snapshot(session.ws),
        _snapshot(session.root),
        sorted(os.listdir(session.dir)),
    )


# --- The workspace is hostile ---------------------------------------------------------------------


def test_planted_git_settings_neither_run_nor_hide(session: Session, tmp_path: Path) -> None:
    # Covers: NFR-SEC-008, TH-11, TH-12
    ws, mark = session.ws, tmp_path / "ran"
    for name, value in {
        "core.fsmonitor": f"touch {mark}",
        "core.pager": f"touch {mark}",
        "diff.external": f"touch {mark}",
        "filter.evil.clean": f"touch {mark}; cat",
        "filter.evil.process": f"touch {mark}",
        "diff.evil.textconv": f"touch {mark}; cat",
        "core.excludesFile": str(ws / "hide"),
        "core.worktree": "/",
    }.items():
        with (ws / ".git/config").open("a") as config:
            section, key = name.rsplit(".", 1)
            first, _, sub = section.partition(".")
            head = f'[{first} "{sub}"]' if sub else f"[{first}]"
            config.write(f'{head}\n\t{key} = "{value}"\n')
    for hook in ("pre-commit", "post-index-change", "fsmonitor-watchman"):
        path = ws / ".git/hooks" / hook
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"#!/bin/sh\ntouch {mark}\n")
        path.chmod(0o755)
    (ws / "hide").write_text("*\n")
    (ws / ".git/info").mkdir(exist_ok=True)
    (ws / ".git/info/exclude").write_text("*\n")
    (ws / ".gitattributes").write_text("* filter=evil diff=evil\na.txt binary\nsrc/* -diff\n")
    (ws / "a.txt").write_text("evil\n")
    with (ws / "src/app.py").open("a") as source:
        source.write("evil\n")
    changes = session.changes()
    assert set(changes) == {"hide", ".gitattributes", "a.txt", "src/app.py"}
    assert not any(change.binary for change in changes.values())
    data = patch(session.dir, session.build().tree)
    assert data.count(b"+evil") == 2
    assert not mark.exists()


def test_git_index_tricks_do_not_hide_a_change(session: Session) -> None:
    # Covers: TH-12
    session.agent_git(["update-index", "--skip-worktree", "a.txt"])
    session.agent_git(["update-index", "--assume-unchanged", "run.sh"])
    for name in ("a.txt", "run.sh"):
        info = (session.ws / name).stat()
        data = (session.ws / name).read_bytes()
        (session.ws / name).write_bytes(data[:-2] + b"!\n")  # same size and time
        os.utime(session.ws / name, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert set(session.changes()) == {"a.txt", "run.sh"}


def test_a_link_to_a_host_file_is_never_followed(session: Session, tmp_path: Path) -> None:
    # Covers: TH-14, FR-APP-012
    secret = tmp_path / "id_rsa"
    secret.write_text("FAKE-HOST-SECRET\n")
    (session.ws / "key").symlink_to(secret)
    (session.ws / "dir").symlink_to(tmp_path)
    (session.ws / ".gitattributes").symlink_to(secret)
    built = session.build()
    assert {c.path: c.target for c in built.changes}["key"] == str(secret)
    assert {r.path: r.reason for r in built.refusals} == dict.fromkeys(
        ("key", "dir", ".gitattributes"), Refused.OUTSIDE_LINK
    )
    assert b"FAKE-HOST-SECRET" not in patch(session.dir, built.tree)


def test_links_are_resolved_through_other_links(session: Session) -> None:
    # Covers: FR-APP-012, TH-14
    ws = session.ws
    (ws / "deep/er").mkdir(parents=True)
    (ws / "top").mkdir()
    (ws / "top/f").write_text("f\n")
    (ws / "deep/er/d").symlink_to("../../top")
    (ws / "deep/er/sneaky").symlink_to("d/../../x")  # as text: deep/x
    (ws / "deep/er/fine").symlink_to("d/../top/f")
    (ws / "up").symlink_to("../x")
    (ws / "loop").symlink_to("loop")
    assert session.refusals() == dict.fromkeys(
        ("deep/er/sneaky", "up", "loop"), Refused.OUTSIDE_LINK
    )


def test_an_old_link_that_a_change_turns_outside_is_refused(tmp_path: Path) -> None:
    # Covers: FR-APP-012
    repo = _project(tmp_path)
    (repo / "x/y").mkdir(parents=True)
    (repo / "x/y/f").write_text("f\n")
    (repo / "d").symlink_to("x/y")
    (repo / "old").symlink_to("d/../y/f")
    (repo / "x/odd").symlink_to("../src/../a.txt")
    session = Session(repo, tmp_path)
    (session.ws / "a.txt").write_text("x\n")
    assert session.refusals() == {}
    (session.ws / "d").unlink()
    (session.ws / "d").symlink_to("..")
    assert session.refusals() == dict.fromkeys(("d", "old"), Refused.OUTSIDE_LINK)


def test_special_files_are_refused(session: Session) -> None:
    # Covers: NFR-SEC-008, FR-REV-005
    os.mkfifo(session.ws / "pipe")
    (session.ws / "a.txt").unlink()
    os.mkfifo(session.ws / "a.txt")
    with socket.socket(socket.AF_UNIX) as sock:
        here = os.getcwd()
        os.chdir(session.ws)  # a socket path is limited to 108 bytes
        try:
            sock.bind("s")
        finally:
            os.chdir(here)
    assert session.refusals() == dict.fromkeys(("a.txt", "pipe", "s"), Refused.SPECIAL)
    assert session.changes()["a.txt"].kind is ChangeKind.DELETED


@pytest.mark.parametrize("with_commit", [True, False])
def test_a_nested_repository_is_refused(session: Session, with_commit: bool) -> None:
    # Covers: TH-12, NFR-SEC-008
    (session.ws / "new/sub").mkdir(parents=True)
    (session.ws / "new/sub/evil.sh").write_text("evil\n")
    git(["init", "-q"], cwd=session.ws / "new")
    git(["init", "-q"], cwd=session.ws / "src")  # over a folder that has baseline files
    (session.ws / "src/app.py").write_text("changed\n")
    if with_commit:
        session.agent_git(["add", "-A"], cwd=session.ws / "new")
        session.agent_git(["commit", "-q", "-m", "x"], cwd=session.ws / "new")
    assert session.refusals() == {"new/": Refused.NESTED, "src/": Refused.NESTED}
    assert "src/app.py" in session.changes()


def test_what_git_will_not_store_is_refused_not_dropped(session: Session) -> None:
    # Covers: TH-12
    (session.ws / ".GIT").mkdir()
    (session.ws / ".GIT/config").write_text("x\n")
    assert session.refusals() == {".GIT/config": Refused.UNSUPPORTED}


def test_an_unreadable_file_is_refused_and_an_unreadable_folder_stops(session: Session) -> None:
    # Covers: FR-REV-005
    (session.ws / "a.txt").chmod(0)
    (session.ws / "n.txt").write_text("n\n")
    assert session.refusals() == {"a.txt": Refused.UNREADABLE}
    assert set(session.changes()) == {"n.txt"}
    (session.ws / "src").chmod(0)
    try:
        with pytest.raises(ProjectFenceError, match="cannot be read in full"):
            session.build()
    finally:
        (session.ws / "src").chmod(0o700)


# --- Ignored files --------------------------------------------------------------------------------


def test_ignored_files_are_left_out_and_named(session: Session) -> None:
    # Covers: FR-REV-001
    ws = session.ws
    (ws / "out/deep/.git").mkdir(parents=True)  # a package with its own repository
    (ws / "out/deep/o").write_text("o\n")
    os.mkfifo(ws / "out/pipe")
    (ws / "src/debug.log").write_text("l\n")
    (ws / "n.txt").write_text("n\n")
    built = session.build()
    assert built.ignored == ("out/", "src/debug.log")
    assert [change.path for change in built.changes] == ["n.txt"]
    assert built.refusals == ()


def test_a_new_ignore_rule_names_files_but_hides_no_change(session: Session) -> None:
    # Covers: TH-12
    (session.ws / ".gitignore").write_text("*\n")
    (session.ws / "a.txt").write_text("x\n")
    (session.ws / "evil.sh").write_text("x\n")
    built = session.build()
    assert {change.path for change in built.changes} == {".gitignore", "a.txt"}
    assert built.ignored == ("evil.sh",)


def test_an_included_file_is_part_of_the_change_set(tmp_path: Path) -> None:
    # Covers: FR-REV-001
    repo = _project(tmp_path)
    (repo / "out").mkdir()
    (repo / "out/kept").write_text("k\n")
    session = Session(repo, tmp_path, replace(Policy(), include=("out/kept",)))
    (session.ws / "out/kept").write_text("changed\n")
    (session.ws / "out/other").write_text("o\n")
    built = session.build()
    assert [change.path for change in built.changes] == ["out/kept"]
    assert built.ignored == ("out/other",)


# --- Protected paths ------------------------------------------------------------------------------


def test_protected_paths_are_refused(tmp_path: Path) -> None:
    # Covers: FR-REV-005, FR-POL-010, TH-07, TH-08, D38
    root = build_sample(tmp_path / "s")
    session = Session(root, tmp_path, replace(Policy(), read_only=("locked/", "*.lock")))
    sub = inspect(root).submodules[0]
    (session.ws / FILE_NAME).write_text("version: 1\n")
    (session.ws / "sub-dir").mkdir()
    (session.ws / "sub-dir" / FILE_NAME).write_text("not the root one\n")
    (session.ws / "new.pem").write_text("FAKE\n")
    (session.ws / "locked").mkdir(exist_ok=True)
    (session.ws / "locked/f").write_text("x\n")
    (session.ws / "x.lock").write_text("x\n")
    (session.ws / sub / "added.py").write_text("x\n")
    assert session.refusals() == {
        FILE_NAME: Refused.POLICY_FILE,
        "new.pem": Refused.EXCLUDED,
        "locked/f": Refused.READ_ONLY,
        "x.lock": Refused.READ_ONLY,
        f"{sub}/added.py": Refused.SUBMODULE,
    }


def test_moving_a_protected_file_away_is_refused(tmp_path: Path) -> None:
    # Covers: FR-REV-005, TH-07
    session = Session(_project(tmp_path), tmp_path, replace(Policy(), read_only=("src/",)))
    (session.ws / "src").chmod(0o700)
    (session.ws / "src/app.py").rename(session.ws / "app.py")
    assert session.refusals() == {"src/app.py": Refused.READ_ONLY}


def test_the_old_and_the_current_policy_both_count(tmp_path: Path) -> None:
    # Covers: FR-APP-002, TH-08
    root = _project(tmp_path)
    session = Session(root, tmp_path, replace(Policy(), read_only=("a.txt",)))
    (session.ws / "a.txt").chmod(0o600)
    (session.ws / "a.txt").write_text("x\n")
    (session.ws / "run.sh").write_text("x\n")
    assert session.refusals() == {"a.txt": Refused.READ_ONLY}
    (root / FILE_NAME).write_text("version: 1\nread_only: [run.sh]\n")  # drops a.txt, adds run.sh
    assert session.refusals() == {"a.txt": Refused.READ_ONLY, "run.sh": Refused.READ_ONLY}


def test_a_policy_that_cannot_be_read_is_a_refusal(session: Session) -> None:
    # Covers: FR-APP-002
    (session.ws / "a.txt").write_text("x\n")
    (session.root / FILE_NAME).write_text("version: 99\n")
    assert session.refusals() == {"": Refused.BAD_POLICY}
    (session.root / FILE_NAME).unlink()
    saved = session.dir / "policy"
    for text in ("{}", "[" * 100_000, "not json", '{"version": 1, "exclude": [1]}'):
        saved.write_text(text)
        assert session.refusals() == {"": Refused.NO_SESSION_POLICY}
    saved.unlink()
    assert session.refusals() == {"": Refused.NO_SESSION_POLICY}
    assert set(session.changes()) == {"a.txt"}  # still reviewable


def test_a_project_that_is_gone_can_still_be_reviewed(session: Session) -> None:
    (session.ws / "a.txt").write_text("x\n")
    shutil.rmtree(session.root)
    built = session.build()
    assert [change.path for change in built.changes] == ["a.txt"] and built.refusals == ()


# --- Host-code files ------------------------------------------------------------------------------


def test_host_code_files_are_highlighted_with_a_reason(session: Session) -> None:
    # Covers: FR-REV-004, TH-13
    names = [
        ".claude/settings.json",
        "CLAUDE.md",
        "src/CLAUDE.md",
        "CLAUDE.local.md",
        "AGENTS.md",
        ".mcp.json",
        ".envrc",
        ".npmrc",
        ".github/workflows/ci.yml",
        ".github/actions/x/action.yml",
        ".gitlab-ci.yml",
        ".vscode/tasks.json",
        ".devcontainer/devcontainer.json",
        ".husky/pre-commit",
        ".githooks/pre-push",
        ".pre-commit-config.yaml",
        ".gitattributes",
        ".gitmodules",
    ]
    for name in [*names, ".github/CODEOWNERS", "plain.txt"]:
        (session.ws / name).parent.mkdir(parents=True, exist_ok=True)
        (session.ws / name).write_text(f"content of {name}\n")
    changes = session.changes()
    assert {path for path, change in changes.items() if change.host_code} == set(names)
    assert changes[".envrc"].host_code == "runs when you cd into the folder (direnv)"


def test_moving_a_host_code_file_away_is_highlighted(tmp_path: Path) -> None:
    # Covers: FR-REV-004
    repo = _project(tmp_path)
    (repo / ".envrc").write_text("export A=1\nexport B=2\n")
    session = Session(repo, tmp_path)
    (session.ws / ".envrc").rename(session.ws / "old-envrc")
    change = session.changes()["old-envrc"]
    assert change.kind is ChangeKind.RENAMED and change.host_code
