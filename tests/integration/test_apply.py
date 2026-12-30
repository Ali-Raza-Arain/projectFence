"""T5.4: ``projectfence apply`` and ``--restore`` (real git, prepared sessions, no runtime)."""

import contextlib
import errno
import io
import json
import os
import shutil
import signal
import stat
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from projectfence import apply as applying
from projectfence.apply import write as write_mod
from projectfence.audit import AuditLog, log_path
from projectfence.cli import apply_command, main
from projectfence.cli.apply_command import apply, restore
from projectfence.errors import Category, ExitCode, Interrupted, ProjectFenceError
from projectfence.policy import FILE_NAME, load
from projectfence.policy.approval import project_id
from projectfence.sessions import lock, records, recovery
from projectfence.sessions.records import Owner, State
from projectfence.system.git import git
from projectfence.system.tracker import TRACKER, Tracker
from support.repos import commit
from support.workspaces import Session, sample_project

DEAD = Owner(0, 0)


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Answer(Terminal):
    """A terminal that does something just before the answer is read."""

    def __init__(self, text: str, before: Callable[[], object] = lambda: None) -> None:
        super().__init__(text)
        self._before = before

    def readline(self, size: int | None = -1, /) -> str:
        self._before()
        return super().readline()


class Killed(BaseException):
    """Stands in for SIGKILL: no error handling of ProjectFence catches it."""


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Session:
    made = Session(sample_project(tmp_path), os.environ)
    made.record()
    monkeypatch.chdir(made.root)
    return made


def _apply(session: Session, stdin: io.StringIO | None = None) -> tuple[int, str, str]:
    """Run ``apply`` on a terminal; an error becomes its exit code and text."""
    out, err = Terminal(), Terminal()
    try:
        code = int(
            apply(session.id, environ=os.environ, stdin=stdin or Answer("y\n"), out=out, err=err)
        )
    except (ProjectFenceError, Interrupted) as exc:
        code = exc.exit_code
        err.write(f"{exc.message}\n{exc.fix}\n")
    finally:
        TRACKER.teardown()
    return code, out.getvalue(), err.getvalue()


def _restore(session: Session, answer: str = "", given: bool = True) -> tuple[int, str]:
    err = Terminal()
    try:
        name = session.id if given else None
        code = int(restore(name, environ=os.environ, stdin=Terminal(answer), err=err))
    except ProjectFenceError as exc:
        code = exc.exit_code
        err.write(f"{exc.message}\n{exc.fix}\n")
    finally:
        TRACKER.teardown()
    return code, err.getvalue()


def _tree(root: Path, *, git_folder: bool = True) -> dict[str, tuple[int, bytes]]:
    """Every item with its mode and content."""
    found = {}
    for folder, dirs, files in os.walk(root):
        if not git_folder and ".git" in dirs:
            dirs.remove(".git")
        for name in [*dirs, *files]:
            path = Path(folder, name)
            data = b""
            if path.is_symlink():
                data = os.fsencode(os.readlink(path))
            elif path.is_file():
                data = path.read_bytes()
            found[str(path.relative_to(root))] = (path.lstat().st_mode, data)
    return found


def _files(root: Path) -> dict[str, tuple[int, bytes]]:
    """Like git sees it: no folders, only the type and the executable bit."""
    return {
        path: (mode & 0o170100, data)
        for path, (mode, data) in _tree(root, git_folder=False).items()
        if not stat.S_ISDIR(mode)
    }


def _events(session: Session) -> list[dict[str, Any]]:
    path = log_path(session.id, os.environ)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines()]


def _agent_works(session: Session) -> int:
    """Every kind of change, folders that become files and the other way round. Returns the number
    of changed files."""
    ws = session.ws
    (ws / "a.txt").write_text("esc \x1b[31m\r\n")
    (ws / "src/app.py").rename(ws / "src/main.py")  # the only file of its folder
    (ws / "run.sh").chmod(0o755)
    (ws / "logo.bin").write_bytes(bytes(range(256)))
    (ws / "link").unlink()
    (ws / "link").symlink_to("run.sh")
    (ws / "gone.txt").unlink()
    (ws / "gone.txt").mkdir()
    (ws / "gone.txt/deep").mkdir()
    (ws / "gone.txt/deep/new").write_text("n\n")
    (ws / os.fsdecode(b"odd \xff\n")).write_text("odd\n")
    return len(session.build().changes)


def _state(session: Session) -> State:
    return records.read(os.environ, session.id).state


def _die(session: Session) -> None:
    """The process that applied is gone."""
    record = records.read(os.environ, session.id)
    records.write(os.environ, replace(record, owner=DEAD))


# --- A successful apply ---------------------------------------------------------------------------


def test_apply_gives_exactly_the_workspace(session: Session) -> None:
    # Covers: FR-APP-001, FR-APP-004, FR-APP-011
    count = _agent_works(session)
    wanted = _files(session.ws)
    code, out, err = _apply(session)
    assert code == 0
    assert _files(session.root) == wanted
    assert f"applied {count} changed files to {session.root}:" in out
    assert "  renamed  src/app.py => src/main.py\n" in out
    assert out.endswith("Changes are uncommitted. Check them with git diff, then commit.\n")
    assert err == f"Apply {count} changed files to {session.root}? [y/N] "
    assert not session.dir.exists()
    assert _events(session)[-1]["event"] == "apply.done"
    assert _events(session)[-1]["files"] == count


def test_a_session_with_a_replacement_applies_and_leaves_the_real_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-WS-012, FR-APP-001, TH-05 (part)
    root = sample_project(tmp_path)
    (root / ".env").write_text("KEY=fake-real\n")
    (root / FILE_NAME).write_text("version: 1\nreplace:\n  .env: a.txt\n  b/x.key: a.txt\n")
    made = Session(root, os.environ, load(root))
    made.record()
    monkeypatch.chdir(root)
    assert (made.ws / ".env").read_text() == "one\ntwo\n"
    (made.ws / "a.txt").write_text("changed\n")
    code, out, _ = _apply(made)
    assert code == 0 and "applied 1 changed file " in out
    assert (root / "a.txt").read_text() == "changed\n"
    assert (root / ".env").read_text() == "KEY=fake-real\n"
    assert not (root / "b").exists()


def test_attributes_of_the_project_do_not_change_the_content(tmp_path: Path) -> None:
    # Covers: FR-APP-004
    root = sample_project(tmp_path)
    (root / ".gitattributes").write_text("* text eol=crlf ident\n*.bin filter=missing\n")
    git(["add", "-A"], cwd=root)
    commit(root, "attributes")
    session = Session(root, os.environ)
    session.record()
    (session.ws / "a.txt").write_bytes(b"one\n$Id$\n")
    (session.ws / "new").write_bytes(b"lf\n")
    (session.ws / "logo.bin").write_bytes(b"\0new\n")
    assert _apply(session)[0] == 0
    assert (root / "a.txt").read_bytes() == b"one\n$Id$\n"
    assert (root / "new").read_bytes() == b"lf\n"
    assert (root / "logo.bin").read_bytes() == b"\0new\n"


def test_the_git_index_and_history_stay(session: Session) -> None:
    # Covers: FR-APP-008
    _agent_works(session)
    before = {p: v for p, v in _tree(session.root).items() if p.startswith(".git/")}
    assert _apply(session)[0] == 0
    assert {p: v for p, v in _tree(session.root).items() if p.startswith(".git/")} == before


def test_permissions(tmp_path: Path) -> None:
    # Covers: FR-APP-004
    root = sample_project(tmp_path)
    (root / "a.txt").chmod(0o600)
    (root / "src/app.py").chmod(0o600)
    (root / "run.sh").chmod(0o640)
    (root / "logo.bin").chmod(0o4755)
    session = Session(root, os.environ)
    session.record()
    ws = session.ws
    (ws / "a.txt").write_text("x\n")
    (ws / "src/app.py").rename(ws / "app2.py")
    (ws / "run.sh").chmod(0o755)
    (ws / "logo.bin").write_bytes(b"\0")
    (ws / "tool").write_text("t\n")
    (ws / "tool").chmod(0o755)
    (ws / "plain").write_text("p\n")
    old = os.umask(0o027)
    try:
        assert _apply(session)[0] == 0
    finally:
        os.umask(old)
    modes = {
        name: stat.S_IMODE((root / name).stat().st_mode)
        for name in ("a.txt", "app2.py", "run.sh", "logo.bin", "tool", "plain")
    }
    assert modes == {
        "a.txt": 0o600,
        "app2.py": 0o600,  # a rename keeps a private file private
        "run.sh": 0o750,
        "logo.bin": 0o755,  # never set-user-ID on content the agent wrote
        "tool": 0o750,
        "plain": 0o640,
    }
    assert not (root / "src").exists()  # like git, an emptied folder goes


def test_a_folder_with_other_files_stays(session: Session) -> None:
    # Covers: FR-APP-009 (part)
    (session.root / "src/mine").write_text("untracked\n")
    (session.ws / "src/app.py").unlink()
    assert _apply(session)[0] == 0
    assert (session.root / "src/mine").read_text() == "untracked\n"


def test_read_only_folders_of_the_agent_do_not_stop_the_removal(
    session: Session, tmp_path: Path
) -> None:
    # Covers: FR-APP-011
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o755)
    cache = session.ws / "out/cache"
    cache.mkdir(parents=True)
    (cache / "file").write_text("x\n")
    (session.ws / "out/link").symlink_to(outside)
    cache.chmod(0o555)
    (session.ws / "a.txt").write_text("x\n")
    assert _apply(session)[0] == 0
    assert not session.dir.exists()
    assert stat.S_IMODE(outside.stat().st_mode) == 0o755  # the link was not followed


def test_a_workspace_that_stays_is_exit_8(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-011
    (session.ws / "a.txt").write_text("x\n")

    def fail(*_: object) -> None:
        raise OSError(errno.EBUSY, "busy")

    with monkeypatch.context() as patched:
        patched.setattr("projectfence.sessions.apply.remove_session_folder", fail)
        code, out, err = _apply(session)
    assert code == ExitCode.CLEANUP and "applied 1 changed file" in out and "busy" in err
    assert (session.root / "a.txt").read_text() == "x\n"
    assert [event["event"] for event in _events(session)] == ["apply.done", "cleanup.failed"]
    assert _state(session) is State.APPLIED
    assert recovery.recover(os.environ).cleaned == []  # its owner is alive
    _die(session)
    assert recovery.recover(os.environ).cleaned == [session.id]
    assert not session.dir.exists()


# --- Approval -------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer", ["", "\n", "n\n", "yep\n"])
def test_without_a_yes_nothing_is_written(session: Session, answer: str) -> None:
    # Covers: FR-APP-001
    _agent_works(session)
    before = _tree(session.root)
    code, out, err = _apply(session, Answer(answer))
    assert code == 0 and "nothing was applied; the session is kept" in err
    assert "changed" in out
    assert _tree(session.root) == before and _state(session) is State.ENDED
    assert session.ws.is_dir()


@pytest.mark.parametrize("missing", ["stdin", "out", "err"])
def test_every_stream_must_be_a_terminal(session: Session, missing: str) -> None:
    # Covers: FR-APP-001
    _agent_works(session)
    before = _tree(session.root)
    streams: dict[str, Any] = {"stdin": Answer("y\n"), "out": Terminal(), "err": Terminal()}
    streams[missing] = io.StringIO("y\n")
    with pytest.raises(ProjectFenceError) as caught:
        apply(session.id, environ=os.environ, **streams)
    assert caught.value.category is Category.USAGE
    assert _tree(session.root) == before


def test_apply_never_assumes_yes(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-APP-001
    calls: list[dict[str, Any]] = []

    def spy(question: str, **options: Any) -> bool:
        calls.append(options)
        return False

    monkeypatch.setattr(apply_command, "confirm", spy)
    _agent_works(session)
    assert _apply(session)[0] == 0
    assert len(calls) == 1 and "assume_yes" not in calls[0] and "yes_flag" not in calls[0]
    assert main(["apply", session.id, "--yes"]) == ExitCode.USAGE


def test_nothing_to_apply(session: Session) -> None:
    # Covers: FR-APP-010 (part)
    (session.ws / "debug.log").write_text("x\n")
    code, out, err = _apply(session)
    assert (code, out) == (0, "")
    assert "nothing to apply" in err and "  debug.log\n" in err
    assert f"projectfence discard {session.id}" in err
    assert _state(session) is State.ENDED


def test_the_summary_names_other_changed_files(session: Session) -> None:
    # Covers: FR-APP-005
    (session.ws / "a.txt").write_text("x\n")
    (session.root / "run.sh").write_text("mine\n")
    code, out, _ = _apply(session)
    assert code == 0
    assert "warning: 1 other project file changed since the session started" in out
    assert (session.root / "run.sh").read_text() == "mine\n"


# --- Refusals -------------------------------------------------------------------------------------


def test_a_refusal_names_every_file_and_changes_nothing(session: Session) -> None:
    # Covers: FR-APP-003, FR-APP-010
    _agent_works(session)
    (session.ws / "x.pem").write_text("FAKE\n")
    (session.root / "a.txt").write_text("mine\n")
    before = _tree(session.root)
    code, out, err = _apply(session)
    assert (code, out) == (ExitCode.REFUSED, "")
    assert "refused: a.txt: changed in the project since the session started\n" in err
    assert "refused: x.pem: excluded by the policy\n" in err
    assert _tree(session.root) == before and _state(session) is State.ENDED
    assert session.ws.is_dir()
    event = _events(session)[-1]
    assert event["event"] == "apply.refused"
    assert event["reasons"] == [
        {"path": "a.txt", "reason": "changed"},
        {"path": "x.pem", "reason": "excluded"},
    ]


def test_changes_while_the_question_waits_are_refused(session: Session) -> None:
    # Covers: FR-APP-003, TH-06, SC-2
    _agent_works(session)

    def edit() -> None:
        (session.root / "a.txt").write_text("newer work\n")

    code, _, err = _apply(session, Answer("y\n", edit))
    assert code == ExitCode.REFUSED and "refused: a.txt: changed" in err
    assert (session.root / "a.txt").read_text() == "newer work\n"
    assert (session.root / "src/app.py").exists()


def test_a_policy_tightened_while_the_question_waits_counts(session: Session) -> None:
    # Covers: FR-APP-002
    (session.ws / "a.txt").write_text("x\n")

    def tighten() -> None:
        (session.root / FILE_NAME).write_text('version: 1\nread_only: ["a.txt"]\n')

    code, _, err = _apply(session, Answer("y\n", tighten))
    assert code == ExitCode.REFUSED and "refused: a.txt: read-only\n" in err, err
    assert (session.root / "a.txt").read_text() == "one\ntwo\n"


def test_the_workspace_is_not_read_again_after_the_summary(session: Session) -> None:
    # Covers: FR-APP-001, FR-APP-004
    (session.ws / "a.txt").write_text("reviewed\n")

    def swap() -> None:
        (session.ws / "a.txt").write_text("swapped\n")

    assert _apply(session, Answer("y\n", swap))[0] == 0
    assert (session.root / "a.txt").read_text() == "reviewed\n"


def test_a_busy_project_is_refused(session: Session) -> None:
    # Covers: FR-SES-007
    (session.ws / "a.txt").write_text("x\n")
    held = lock.acquire(os.environ, project_id(session.root), tracker=Tracker())
    try:
        assert _apply(session)[0] == ExitCode.REFUSED
    finally:
        held.release()
    session.record(State.RUNNING)
    assert _apply(session)[0] == ExitCode.REFUSED


def test_a_missing_project_is_exit_4(session: Session, tmp_path: Path) -> None:
    # Covers: FR-APP-009
    (session.ws / "a.txt").write_text("x\n")
    session.root.rename(tmp_path / "moved")
    assert _apply(session)[0] == ExitCode.PROJECT
    session.root.symlink_to(tmp_path / "moved")
    assert _apply(session)[0] == ExitCode.PROJECT


def test_without_a_log_nothing_is_applied(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-AUD-001 (part)
    (session.ws / "a.txt").write_text("x\n")

    def fail(*_: object) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(AuditLog, "open", fail)
    assert _apply(session)[0] == ExitCode.ENVIRONMENT
    assert (session.root / "a.txt").read_text() == "one\ntwo\n"


# --- Failures and kills while writing -------------------------------------------------------------


def _stop_at(monkeypatch: pytest.MonkeyPatch, step: int, error: BaseException) -> list[int]:
    """Raise ``error`` at the ``step``-th system call that changes or syncs something, anywhere in
    the apply. Returns the calls seen, so a test can tell when ``step`` was past the end."""
    seen: list[int] = []

    def wrap(real: Callable[..., Any]) -> Callable[..., Any]:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            seen.append(1)
            # After a kill nothing runs any more, not even the cleanup of a temporary file.
            if len(seen) == step or (len(seen) > step and isinstance(error, Killed)):
                raise error
            return real(*args, **kwargs)

        return wrapped

    class Os:
        def __getattr__(self, name: str) -> Any:
            return getattr(os, name)

    fake: Any = Os()
    for name in ("replace", "unlink", "rmdir", "mkdir", "symlink", "fsync", "fchmod"):
        setattr(fake, name, wrap(getattr(os, name)))
    monkeypatch.setattr(write_mod, "os", fake)
    return seen


def test_a_failure_at_any_step_restores_the_project(session: Session) -> None:
    # Covers: FR-APP-006, NFR-REL-003
    _agent_works(session)
    (session.root / "src").chmod(0o750)
    before = _tree(session.root)
    step = 0
    while True:
        step += 1
        with pytest.MonkeyPatch.context() as patched:
            seen = _stop_at(patched, step, OSError(errno.ENOSPC, "disk full"))
            code, _, err = _apply(session)
        if len(seen) < step:
            break
        assert code == ExitCode.ENVIRONMENT, (step, err)
        assert "disk full" in err and "the project is as it was before" in err, (step, err)
        assert _tree(session.root) == before, step
        assert _state(session) is State.ENDED
        assert not (session.dir / "apply").exists()
        assert _events(session)[-1]["event"] == "apply.restored"
        assert _events(session)[-1]["cause"] == "write_failed"
    assert step > 25 and code == 0
    assert (session.root / "src/main.py").exists()


def test_a_kill_at_any_step_can_be_restored(session: Session) -> None:
    # Covers: FR-APP-007, NFR-REL-003, TH-22
    _agent_works(session)
    before = _tree(session.root)
    step = leftovers = 0
    while True:
        step += 1
        with pytest.MonkeyPatch.context() as patched:
            seen = _stop_at(patched, step, Killed())
            with contextlib.suppress(Killed):
                _apply(session)
        if len(seen) < step:
            break
        assert _state(session) is State.APPLYING
        leftovers += any(".projectfence-" in path for path in _tree(session.root))
        _die(session)
        assert _restore(session)[0] == 0, step
        assert _tree(session.root) == before, step
        assert _state(session) is State.ENDED and session.ws.is_dir()
        assert _events(session)[-1]["cause"] == "interrupted"
    assert step > 25 and leftovers > 5  # the restore also had temporary files to remove


def _interrupt(session: Session, step: int = 14) -> None:
    """Leave a half-done apply of a dead process."""
    with pytest.MonkeyPatch.context() as patched:
        _stop_at(patched, step, Killed())
        with pytest.raises(Killed):
            _apply(session)
    _die(session)


def test_a_restore_that_is_killed_can_run_again(session: Session) -> None:
    # Covers: FR-APP-007, NFR-REL-003
    _agent_works(session)
    before = _tree(session.root)
    _interrupt(session, 30)
    step = 0
    while True:
        step += 1
        with pytest.MonkeyPatch.context() as patched:
            seen = _stop_at(patched, step, Killed())
            with contextlib.suppress(Killed):
                _restore(session)
        if len(seen) < step:
            break
        assert _state(session) is State.APPLYING
    assert step > 10
    assert _tree(session.root) == before and _state(session) is State.ENDED


def test_a_kill_before_the_first_write_leaves_an_ended_session(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-006, FR-APP-007
    _agent_works(session)
    before = _tree(session.root)
    real = records.write

    def killed(environ: Any, record: records.Record) -> None:
        if record.state is State.APPLYING:
            raise Killed
        real(environ, record)

    with monkeypatch.context() as patched:
        patched.setattr(records, "write", killed)
        with pytest.raises(Killed):
            _apply(session)
    assert (session.dir / "apply/journal.json").exists()  # on disk before the state says so
    assert _tree(session.root) == before and _state(session) is State.ENDED
    assert _apply(session)[0] == 0  # the leftover backup is in nobody's way


def test_an_edit_during_the_apply_is_not_lost(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-003, FR-APP-006, TH-06
    (session.ws / "a.txt").write_text("agent\n")
    (session.ws / "run.sh").write_text("agent\n")
    real = write_mod._put

    def put(root: Path, path: str, *rest: Any) -> None:
        real(root, path, *rest)
        if path == "a.txt":
            (root / "run.sh").write_text("mine\n")

    monkeypatch.setattr(write_mod, "_put", put)
    code, _, err = _apply(session)
    assert code == ExitCode.REFUSED and "run.sh changed while" in err
    assert (session.root / "run.sh").read_text() == "mine\n"
    assert (session.root / "a.txt").read_text() == "one\ntwo\n"
    assert _state(session) is State.ENDED
    assert _events(session)[-1]["cause"] == "stale"


def test_an_edit_of_a_file_already_written_is_not_overwritten(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-006, FR-APP-007, TH-06
    (session.ws / "a.txt").write_text("agent\n")
    (session.ws / "run.sh").write_text("agent\n")
    real = write_mod._put

    def put(root: Path, path: str, *rest: Any) -> None:
        if path == "run.sh":
            (root / "a.txt").write_text("mine\n")
            raise OSError(errno.ENOSPC, "full")
        real(root, path, *rest)

    with monkeypatch.context() as patched:
        patched.setattr(write_mod, "_put", put)
        code, _, err = _apply(session)
    assert code == ExitCode.ENVIRONMENT and "--restore" in err
    assert (session.root / "a.txt").read_text() == "mine\n"
    assert _state(session) is State.APPLYING
    assert "a.txt" in _restore(session, "n\n")[1]  # and the restore asks


def test_other_content_than_reviewed_is_never_written(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-004
    (session.ws / "a.txt").write_text("agent\n")
    real = write_mod.contents
    monkeypatch.setattr(
        write_mod, "contents", lambda *args: [(change, b"other\n") for change, _ in real(*args)]
    )
    monkeypatch.setattr(write_mod, "_put", lambda *_: pytest.fail("written"))
    assert _apply(session)[0] == ExitCode.REFUSED
    assert (session.root / "a.txt").read_text() == "one\ntwo\n"


def test_the_result_is_checked_after_writing(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-004, NFR-REL-003
    (session.ws / "a.txt").write_text("agent\n")
    real = write_mod._put

    def put(root: Path, path: str, *rest: Any) -> None:
        real(root, path, *rest)
        (root / path).write_text("damaged\n")

    monkeypatch.setattr(write_mod, "_put", put)
    code, out, err = _apply(session)
    assert code == ExitCode.ENVIRONMENT and "applied" not in out and "--restore" in err
    assert _state(session) is State.APPLYING
    code, err = _restore(session, "y\n")  # the restore checks its own result too
    assert code == ExitCode.ENVIRONMENT and "could not be put back" in err
    assert _state(session) is State.APPLYING


def test_an_original_that_changed_is_not_backed_up(session: Session) -> None:
    # Covers: FR-APP-003, FR-APP-006
    (session.ws / "a.txt").write_text("agent\n")
    copied = applying.load_fingerprints(session.dir)
    assert copied is not None
    (session.root / "a.txt").write_text("mine\n")
    with pytest.raises(applying.Stale):
        applying.prepare(session.root, session.dir, session.build(), copied)
    assert not (session.dir / "apply").exists()


def test_a_removed_folder_comes_back_with_its_mode(session: Session) -> None:
    # Covers: FR-APP-006, NFR-REL-003
    (session.ws / "src/app.py").unlink()
    (session.root / "src").chmod(0o750)
    before = _tree(session.root)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(records, "write", _kill_on(State.APPLIED))
        with pytest.raises(Killed):
            _apply(session)
    assert not (session.root / "src").exists()
    _die(session)
    assert _restore(session)[0] == 0
    assert _tree(session.root) == before


def test_a_folder_swapped_for_a_link_is_not_followed(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-009, TH-14
    outside = tmp_path / "outside"
    outside.mkdir()
    (session.ws / "src/app.py").write_text("agent\n")
    shutil.copy2(session.root / "src/app.py", outside / "app.py")
    before = _tree(outside)
    real = write_mod.Writer.write

    def swapped(self: write_mod.Writer) -> None:
        (session.root / "src").rename(session.root / "moved")
        (session.root / "src").symlink_to(outside)
        real(self)

    monkeypatch.setattr(write_mod.Writer, "write", swapped)
    assert _apply(session)[0] == ExitCode.REFUSED
    assert _tree(outside) == before


def test_a_failed_restore_keeps_the_backup(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-APP-006, FR-APP-007
    _agent_works(session)
    before = _tree(session.root)

    def fail(*_: object) -> None:
        raise OSError(errno.EIO, "broken")

    with monkeypatch.context() as patched:
        _stop_at(patched, 14, OSError(errno.EIO, "broken"))
        patched.setattr(applying, "restore", fail)
        code, _, err = _apply(session)
    assert code == ExitCode.ENVIRONMENT
    assert "could not be put back completely" in err
    assert f"projectfence apply {session.id} --restore" in err
    assert _state(session) is State.APPLYING
    assert _restore(session)[0] == 0
    assert _tree(session.root) == before


def test_a_signal_leaves_the_journal_and_says_so(session: Session) -> None:
    # Covers: FR-APP-007, FR-SES-003
    _agent_works(session)
    before = _tree(session.root)
    with pytest.MonkeyPatch.context() as patched:
        _stop_at(patched, 14, Interrupted(signal.SIGINT))
        code, _, err = _apply(session)
    assert code == 130
    assert f"put it back with 'projectfence apply {session.id} --restore'" in err
    assert _state(session) is State.APPLYING and _tree(session.root) != before
    code, _, err = _apply(session)  # not on top of a half-done one
    assert code == ExitCode.REFUSED and "an earlier apply" in err and "--restore" in err
    assert _restore(session)[0] == 0
    assert _tree(session.root) == before


# --- After an interrupted apply -------------------------------------------------------------------


def test_the_next_command_warns_and_run_refuses(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-APP-007
    _agent_works(session)
    _interrupt(session)
    half = _tree(session.root)
    assert main(["list"]) == 0
    err = capsys.readouterr().err
    assert f"warning: the apply of session {session.id} was interrupted" in err
    assert f"'projectfence apply {session.id} --restore'" in err
    assert main(["run"]) == ExitCode.REFUSED
    assert f"projectfence apply {session.id} --restore" in capsys.readouterr().err
    assert _tree(session.root) == half  # nothing is restored without being asked
    assert main(["apply", "--restore"]) == 0  # finds the interrupted one by itself
    assert _state(session) is State.ENDED


def test_a_running_apply_is_not_called_interrupted(session: Session) -> None:
    # Covers: FR-APP-007
    session.record(State.APPLYING)  # its owner is this live process
    assert recovery.recover(os.environ) == recovery.Report()


@pytest.mark.parametrize("answer", ["n\n", "y\n"])
def test_restore_asks_before_it_overwrites_an_edit(session: Session, answer: str) -> None:
    # Covers: FR-APP-007
    _agent_works(session)
    before = _tree(session.root)
    _interrupt(session, 40)
    (session.root / "a.txt").write_text("edited after the crash\n")
    half = _tree(session.root)
    code, err = _restore(session, answer)
    assert code == 0 and "edited after the apply stopped:\n  a.txt\n" in err
    if answer == "y\n":
        assert _tree(session.root) == before and _state(session) is State.ENDED
    else:
        assert "nothing was restored; the backup is kept" in err
        assert _tree(session.root) == half and _state(session) is State.APPLYING
        assert (session.dir / "apply/journal.json").exists()


def test_restore_says_when_it_will_delete_a_file(session: Session) -> None:
    # Covers: FR-APP-007
    _agent_works(session)
    before = _tree(session.root)
    _interrupt(session, 14)
    (session.root / "src/main.py").write_text("mine\n")
    code, err = _restore(session, "y\n")
    assert code == 0
    assert (
        "  src/main.py (will be deleted: it was not there before the apply)\n"
        "Overwrite or delete 1 edited file to put the project back? [y/N] " in err
    )
    assert _tree(session.root) == before


def test_restore_needs_a_terminal_only_to_ask(session: Session) -> None:
    # Covers: FR-APP-007
    _agent_works(session)
    _interrupt(session, 40)
    (session.root / "a.txt").write_text("edited\n")
    with pytest.raises(ProjectFenceError) as caught:
        restore(session.id, environ=os.environ, stdin=io.StringIO("y\n"), err=io.StringIO())
    assert caught.value.category is Category.USAGE
    assert (session.root / "a.txt").read_text() == "edited\n"


def test_restore_never_deletes_a_new_file(session: Session) -> None:
    # Covers: FR-APP-007, SC-2
    (session.ws / "made").mkdir()
    (session.ws / "made/file").write_text("x\n")
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(write_mod.Writer, "_claim", _kill_after(write_mod.Writer._claim, 1))
        patched.setattr(records, "write", _kill_on(State.APPLIED))
        with pytest.raises(Killed):
            _apply(session)
    _die(session)
    (session.root / "made/mine").write_text("mine\n")
    assert _restore(session)[0] == 0
    assert (session.root / "made/mine").read_text() == "mine\n"
    assert not (session.root / "made/file").exists()


def _kill_after(real: Callable[..., Any], calls: int) -> Callable[..., Any]:
    left = [calls]

    def wrapped(*args: Any) -> Any:
        if not left[0]:
            raise Killed
        left[0] -= 1
        return real(*args)

    return wrapped


def _kill_on(state: State) -> Callable[..., None]:
    real = records.write

    def wrapped(environ: Any, record: records.Record) -> None:
        if record.state is state:
            raise Killed
        real(environ, record)

    return wrapped


def test_nothing_to_restore(session: Session) -> None:
    # Covers: FR-APP-007
    for given in (True, False):
        code, err = _restore(session, given=given)
        assert (code, err) == (0, "nothing to restore: no apply was interrupted\n")


@pytest.mark.parametrize("damage", ["gone", "text", "path"])
def test_a_damaged_journal_restores_nothing(session: Session, damage: str) -> None:
    # Covers: FR-APP-007, FR-APP-009
    _agent_works(session)
    _interrupt(session)
    half = _tree(session.root)
    path = session.dir / "apply/journal.json"
    if damage == "gone":
        path.unlink()
    elif damage == "text":
        path.write_text("{")
    else:
        data = json.loads(path.read_text())
        data["items"][0]["path"] = "../outside"
        path.write_text(json.dumps(data))
    code, err = _restore(session)
    assert code == ExitCode.ENVIRONMENT and "the old files are in" in err
    assert _tree(session.root) == half and _state(session) is State.APPLYING


def test_a_damaged_backup_is_never_written(session: Session) -> None:
    # Covers: FR-APP-006
    _agent_works(session)
    _interrupt(session, 40)
    for backup in (session.dir / "apply").glob("old-*"):
        backup.write_text("damaged\n")
    assert _restore(session)[0] == ExitCode.ENVIRONMENT
    assert _state(session) is State.APPLYING
    assert not any(data == b"damaged\n" for _, data in _tree(session.root).values())
