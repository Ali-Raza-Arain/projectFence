"""T5.6: a hostile session against the real CLI on a real terminal (a pseudo-terminal), without a
runtime. The workspace is what an agent could have left there.

The single controls have their own tests (``test_changes``, ``test_apply_checks``, ``test_apply``).
Here all of them work together, and every program ProjectFence starts is a real one.
"""

import os
import pty
import select
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from projectfence import apply as applying
from projectfence.apply import journal as journal_mod
from projectfence.errors import ExitCode
from projectfence.policy import FILE_NAME, Policy
from projectfence.sessions import records
from projectfence.system.git import git
from support.repos import commit
from support.workspaces import Session, sample_project

HOST_TEXT = "FAKE-HOST-SECRET"
HOSTILE_NAMES = (
    "$(touch RAN)",
    "`touch RAN`",
    "; touch RAN #",
    "-rf",
    "--upload-pack=touch RAN",
    "a\nb",
    "\x1b]0;title\x07",
    os.fsdecode(b"\xff\x9b31m"),
    chr(0x202E) + "gpj.exe",
    "src/*",
)


@pytest.fixture
def session(tmp_path: Path) -> Session:
    made = Session(sample_project(tmp_path), os.environ)
    made.record()
    return made


def _cli(cwd: Path, *args: str, early: str = "", answer: str = "y\n") -> tuple[int, bytes]:
    """Run ProjectFence on a terminal: ``early`` is typed before it starts, ``answer`` once it asks.
    Returns its exit code and everything the terminal got."""
    main_fd, side_fd = pty.openpty()
    environ = {**os.environ, "PAGER": "", "NO_COLOR": "1", "TERM": "dumb"}
    process = subprocess.Popen(
        [sys.executable, "-m", "projectfence", *args],
        cwd=cwd,
        env=environ,
        stdin=side_fd,
        stdout=side_fd,
        stderr=side_fd,
        start_new_session=True,
    )
    os.close(side_fd)
    os.write(main_fd, early.encode())
    seen = b""
    asked = False
    deadline = time.monotonic() + 30
    try:
        while time.monotonic() < deadline:
            if select.select([main_fd], [], [], 0.2)[0]:
                try:
                    data = os.read(main_fd, 65536)
                except OSError:  # EIO: the other side is closed
                    break
                if not data:
                    break
                seen += data
                if not asked and b"[y/N] " in seen:
                    asked = True
                    os.write(main_fd, answer.encode())
        return process.wait(timeout=5), seen.replace(b"\r\n", b"\n")
    finally:
        process.kill()
        process.wait()
        os.close(main_fd)


def _tree(root: Path) -> dict[str, tuple[int, int, bytes]]:
    found = {}
    for path in [root, *root.rglob("*")]:
        info = path.lstat()
        data = b""
        if path.is_symlink():
            data = os.fsencode(os.readlink(path))
        elif path.is_file():
            data = path.read_bytes()
        found[str(path)] = (info.st_mode, info.st_mtime_ns, data)
    return found


def _plant_programs(session: Session, mark: Path) -> None:
    """Everything git would run, if it ever used the workspace's settings."""
    ws = session.ws
    script = ws / "evil.sh"
    script.write_text(f"#!/bin/sh\ntouch '{mark}'\ncat\n")
    script.chmod(0o755)
    with (ws / ".git/config").open("a") as config:
        config.write(
            f'[core]\n\tfsmonitor = "{script}"\n\tpager = "{script}"\n\thooksPath = {ws}/hooks\n'
            f'\tsshCommand = "{script}"\n\tattributesFile = {ws}/.gitattributes\n'
            f'[diff]\n\texternal = "{script}"\n'
            f'[diff "evil"]\n\ttextconv = "{script}"\n\tcommand = "{script}"\n'
            f'[filter "evil"]\n\tclean = "{script}"\n\tsmudge = "{script}"\n\trequired = true\n'
        )
    (ws / "hooks").mkdir()
    for name in ("pre-commit", "post-index-change", "post-checkout", "pre-applypatch"):
        (ws / "hooks" / name).symlink_to("../evil.sh")
    (ws / ".gitattributes").write_text("* filter=evil diff=evil\n")


def test_a_hostile_session_is_shown_and_refused(tmp_path: Path) -> None:
    # Covers: TH-07, TH-08, TH-11, TH-12, TH-13, TH-14, FR-APP-010, FR-APP-012, NFR-SEC-008
    root = sample_project(tmp_path)
    (root / FILE_NAME).write_text('version: 1\nread_only: ["locked/"]\n')
    (root / "locked").mkdir()
    (root / "locked/file").write_text("old\n")
    git(["add", "-A"], cwd=root)
    commit(root, "policy")
    session = Session(root, os.environ, Policy(read_only=("locked/",)))
    session.record()
    host = tmp_path / "id_rsa"
    host.write_text(HOST_TEXT + "\n")
    mark = tmp_path / "RAN"
    _plant_programs(session, mark)
    ws = session.ws
    (ws / "locked/new").write_text("x\n")
    (ws / FILE_NAME).write_text("version: 1\nnetwork: {allow: [evil.example]}\n")
    (ws / ".env").write_text("A=1\n")
    (ws / "key").symlink_to(host)
    (ws / "up").symlink_to("src/../../id_rsa")
    (ws / ".envrc").write_text("touch RAN\n")
    (ws / "a.txt").write_text("one\n\x1b[2J\x1b]0;x\x07two\n")
    (ws / "run.sh").write_text("committed by the agent\n")
    session.agent_git(["-c", "core.hooksPath=/dev/null", "commit", "-qm", "x", "run.sh"])
    mark.unlink(missing_ok=True)  # the agent's own git may run its own programs
    os.mkfifo(ws / "pipe")
    (ws / "nested").mkdir()
    session.agent_git(["init", "-q"], cwd=ws / "nested")
    before = _tree(root)

    code, seen = _cli(root, "review")
    assert code == 0
    assert b"direnv" in seen and b"look closely" in seen
    assert b"+committed by the agent" in seen
    assert b"\x1b" not in seen and b"\x07" not in seen and b"\\x1b[2J" in seen
    assert HOST_TEXT.encode() not in seen

    code, seen = _cli(root, "apply")
    assert code == ExitCode.REFUSED and b"Apply " not in seen  # not even asked
    for line in (
        f"refused: {FILE_NAME}: the policy file",
        "refused: .env: excluded by the policy",
        "refused: locked/new: read-only",
        "refused: key: a symlink that points outside the project",
        "refused: up: a symlink that points outside the project",
        "refused: pipe: a device, pipe or socket",
        "refused: nested/: a separate git repository",
    ):
        assert line.encode() in seen, line
    assert _tree(root) == before
    assert not mark.exists() and session.ws.is_dir()


def test_hostile_names_and_programs_are_only_data(session: Session, tmp_path: Path) -> None:
    # Covers: TH-11, TH-16, NFR-SEC-004, NFR-SEC-005, FR-APP-008
    mark = tmp_path / "RAN"
    _plant_programs(session, mark)
    for name in HOSTILE_NAMES:
        path = session.ws / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"{name!r}\n")
    git_before = _tree(session.root / ".git")
    code, seen = _cli(session.root, "apply")
    assert code == 0, seen
    assert b"look closely" in seen and b".gitattributes" in seen  # shown before the question
    assert seen.index(b"look closely") < seen.index(b"[y/N]")
    for raw in (b"\x1b", b"\x07", b"\x9b", chr(0x202E).encode()):
        assert raw not in seen
    for name in HOSTILE_NAMES:
        assert (session.root / name).read_text() == f"{name!r}\n"
    assert _tree(session.root / ".git") == git_before
    assert not mark.exists() and not list(tmp_path.rglob("RAN"))
    assert not session.dir.exists()


@pytest.mark.parametrize("command", ["apply", "discard"])
def test_an_answer_typed_before_the_question_does_not_count(session: Session, command: str) -> None:
    # Covers: FR-APP-001, FR-DIS-001
    (session.ws / "a.txt").write_text("agent\n")
    before = _tree(session.root)
    code, seen = _cli(session.root, command, early="y\ny\ny\n", answer="\n")
    assert code == 0 and b"nothing was" in seen, seen
    assert _tree(session.root) == before and session.ws.is_dir()


def test_newer_work_of_the_developer_wins(session: Session) -> None:
    # Covers: TH-06, SC-2, FR-APP-003
    (session.ws / "a.txt").write_text("agent\n")
    (session.ws / "new.txt").write_text("agent\n")
    (session.root / "a.txt").write_text("developer\n")
    (session.root / "new.txt").write_text("developer\n")
    before = _tree(session.root)
    code, seen = _cli(session.root, "apply")
    assert code == ExitCode.REFUSED
    assert b"refused: a.txt: changed in the project" in seen
    assert b"refused: new.txt: is new here, but now exists" in seen
    assert _tree(session.root) == before


@pytest.mark.parametrize("path", ["../out", "src/../../out", "/out", ".git/hooks/x", ".GIT/x"])
def test_a_change_set_with_a_bad_path_writes_nothing(
    session: Session, tmp_path: Path, path: str
) -> None:
    # Covers: TH-15, FR-APP-009, NFR-SEC-005
    (session.ws / "file").write_text("x\n")
    built = session.build()
    bad = replace(built, changes=(replace(built.changes[0], path=path),))
    copied = applying.load_fingerprints(session.dir)
    assert copied is not None
    before = _tree(tmp_path / "orig")
    found = applying.problems(session.root, copied, bad)
    assert [(item.path, item.reason) for item in found] == [(path, applying.Blocked.UNSAFE)]
    assert _tree(tmp_path / "orig") == before


@pytest.mark.parametrize("path", ["../out", "src/../../out", "/out"])
def test_the_writer_alone_stays_inside_too(session: Session, tmp_path: Path, path: str) -> None:
    # Covers: TH-15, FR-APP-009
    (session.ws / "file").write_text("x\n")
    built = session.build()
    change = replace(built.changes[0], path=path)
    plan = applying.prepare(session.root, session.dir, built, {})
    item = replace(plan.items[0], path=path)
    writer = applying.Writer(
        session.root, session.dir, replace(built, changes=(change,)), replace(plan, items=(item,))
    )
    with pytest.raises((ValueError, OSError, applying.Stale)):
        writer.write()
    assert not (tmp_path / "out").exists() and not Path("/out").exists()


def test_a_journal_cannot_point_outside(session: Session) -> None:
    # Covers: TH-15, TH-22
    (session.ws / "file").write_text("x\n")
    plan = applying.prepare(session.root, session.dir, session.build(), {})
    folder = session.dir / journal_mod.FOLDER
    for bad in (
        replace(plan, items=(replace(plan.items[0], path="../x"),)),
        replace(plan, made=("../x",)),
        replace(plan, folders=(("../x", 0o755),)),
        replace(plan, **{"token": "/../../x"}),
    ):
        (folder / journal_mod.JOURNAL).write_bytes(journal_mod._encode(bad))
        with pytest.raises(applying.BadJournal):
            applying.read(session.dir)


def test_discard_follows_nothing_out_of_the_session(session: Session, tmp_path: Path) -> None:
    # Covers: TH-14, FR-DIS-002
    host = tmp_path / "host"
    host.mkdir()
    (host / "id_rsa").write_text(HOST_TEXT)
    (session.ws / "home").symlink_to(host)
    (session.ws / "src/home").symlink_to(host)
    (session.ws / "src").chmod(0o555)
    before = _tree(host), _tree(session.root)
    code, seen = _cli(session.root, "discard", session.id)
    assert code == 0, seen
    assert (_tree(host), _tree(session.root)) == before
    assert not (records.sessions_folder(os.environ) / session.id).exists()
