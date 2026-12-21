"""T5.5: ``projectfence discard`` (real git, prepared sessions, no runtime)."""

import errno
import io
import json
import os
import shutil
import stat
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from projectfence.audit import AuditLog, log_path
from projectfence.cli import main
from projectfence.cli.discard_command import discard
from projectfence.errors import ExitCode, ProjectFenceError
from projectfence.policy.approval import project_id
from projectfence.sessions import discard as session_discard
from projectfence.sessions import lock, records, recovery
from projectfence.sessions.records import Owner, State
from projectfence.system.tracker import TRACKER, Tracker
from projectfence.workspace.copy import remove_session_folder
from support.workspaces import Session, sample_project


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


class Killed(BaseException):
    """Stands in for SIGKILL."""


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


def _discard(session: Session, answer: str = "y\n", *, yes: bool = False) -> tuple[int, str, str]:
    out, err = Terminal(), Terminal()
    try:
        code = int(
            discard(
                session.id,
                assume_yes=yes,
                environ=os.environ,
                stdin=Terminal(answer),
                out=out,
                err=err,
            )
        )
    except ProjectFenceError as exc:
        code = exc.exit_code
        err.write(f"{exc.message}\n{exc.fix}\n")
    finally:
        TRACKER.teardown()
    return code, out.getvalue(), err.getvalue()


def _tree(root: Path) -> dict[str, tuple[int, int, bytes]]:
    found = {}
    for path in [root, *root.rglob("*")]:
        info = path.lstat()
        data = path.read_bytes() if stat.S_ISREG(info.st_mode) else b""
        found[str(path)] = (info.st_mode, info.st_mtime_ns, data)
    return found


def _events(session: Session) -> list[str]:
    lines = log_path(session.id, os.environ).read_text().splitlines()
    return [json.loads(line)["event"] for line in lines]


def _fail(code: int) -> Callable[..., None]:
    def fail(*_: Any) -> None:
        raise OSError(code, os.strerror(code))

    return fail


def _die(session: Session) -> None:
    record = records.read(os.environ, session.id)
    records.write(os.environ, replace(record, owner=Owner(0, 0)))


def test_only_this_session_is_deleted(session: Session, tmp_path: Path) -> None:
    # Covers: FR-DIS-001, FR-DIS-002, FR-DIS-003, FR-AUD-004
    other = Session(session.root, os.environ, session_id="zzz999")
    other.record()
    outside = tmp_path / "outside"
    (outside / "sub").mkdir(parents=True)
    (outside / "file").write_text("host\n")
    (session.ws / "link").unlink()
    (session.ws / "link").symlink_to(outside)
    (session.ws / "locked").mkdir()
    (session.ws / "locked/file").write_text("x\n")
    (session.ws / "locked").chmod(0o555)
    kept = [_tree(path) for path in (session.root, other.dir, outside)]
    code, out, err = _discard(session)
    assert code == 0
    assert err == "Delete session abc123 and its 2 unapplied changes? [y/N] "
    log = log_path(session.id, os.environ)
    assert out == f"session abc123 was deleted\nits log is kept: {log}\n"
    assert not session.dir.exists()
    assert [_tree(path) for path in (session.root, other.dir, outside)] == kept
    assert _events(session) == ["discard.done"]


@pytest.mark.parametrize("answer", ["", "\n", "n\n"])
def test_without_a_yes_nothing_is_deleted(session: Session, answer: str) -> None:
    # Covers: FR-DIS-001
    before = _tree(session.ws)
    code, out, err = _discard(session, answer)
    assert (code, out) == (0, "") and err.endswith("nothing was deleted\n")
    assert _tree(session.ws) == before
    assert records.read(os.environ, session.id).state is State.ENDED


def test_without_a_terminal_it_needs_yes(
    session: Session, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-DIS-001
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))
    assert main(["discard"]) == ExitCode.USAGE
    assert "--yes" in capsys.readouterr().err and session.dir.exists()
    assert main(["discard", "--yes"]) == 0  # without an ID: the newest ended session
    assert not session.dir.exists()


def test_work_outside_the_count_is_named(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-DIS-001
    os.mkfifo(session.ws / "pipe")
    err = _discard(session, "n\n")[2]
    assert err.startswith("also deleted: 1 item that apply would refuse\n")
    assert "its 0 unapplied changes?" in err
    monkeypatch.setattr("projectfence.cli.discard_command.change_set", _fail(errno.EIO))
    code, _, err = _discard(session)
    assert code == 0 and "unapplied changes (they could not be counted)?" in err
    assert not session.dir.exists()


def test_a_missing_project(session: Session, tmp_path: Path) -> None:
    # Covers: FR-DIS-001, FR-DIS-002
    session.record(State.APPLYING)  # its backup has no project to go back to
    os.chdir(tmp_path)
    shutil.rmtree(session.root)
    assert _discard(session)[0] == 0
    assert not session.dir.exists()


@pytest.mark.parametrize("state", [State.READY, State.RUNNING, State.STALE, State.APPLYING])
def test_a_session_in_use_is_refused(session: Session, state: State) -> None:
    # Covers: FR-DIS-002
    session.record(state)
    code, _, err = _discard(session, yes=True)
    assert code == ExitCode.REFUSED and session.ws.is_dir()
    assert ("projectfence apply abc123 --restore" in err) == (state is State.APPLYING)


def test_a_busy_project_is_refused(session: Session) -> None:
    # Covers: FR-DIS-002, FR-SES-007
    held = lock.acquire(os.environ, project_id(session.root), tracker=Tracker())
    try:
        assert _discard(session, yes=True)[0] == ExitCode.REFUSED
    finally:
        held.release()
    assert session.ws.is_dir()


def test_an_apply_that_began_before_the_lock_is_seen(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-DIS-002
    real = lock.acquire

    def late(*args: Any, **kwargs: Any) -> lock.ProjectLock:
        session.record(State.APPLYING)
        return real(*args, **kwargs)

    monkeypatch.setattr(lock, "acquire", late)
    assert _discard(session, yes=True)[0] == ExitCode.REFUSED
    assert session.ws.is_dir()


def test_an_incomplete_deletion_is_exit_8(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-DIS-001, FR-DIS-003
    with monkeypatch.context() as patched:
        patched.setattr(session_discard, "remove_session_folder", _fail(errno.EBUSY))
        code, out, err = _discard(session)
    assert (code, out) == (ExitCode.CLEANUP, "") and str(session.dir) in err
    assert _events(session) == ["cleanup.failed"]
    assert records.read(os.environ, session.id).state is State.DISCARDED
    assert recovery.recover(os.environ).cleaned == []  # its owner is alive
    _die(session)
    assert recovery.recover(os.environ).cleaned == [session.id]
    assert not session.dir.exists()


def test_the_record_goes_last(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-DIS-001, NFR-REL-002 (part)
    real = shutil.rmtree
    record = session.dir / "session.json"
    deleted: list[Path] = []

    def rmtree(path: Any) -> None:
        deleted.append(Path(path))
        assert record.exists()
        assert Path(path) != session.dir or os.listdir(path) == ["session.json"]
        real(path)

    rmtree.avoids_symlink_attacks = True  # type: ignore[attr-defined]
    monkeypatch.setattr(shutil, "rmtree", rmtree)
    remove_session_folder(os.environ, session.id)
    assert deleted[-1] == session.dir and len(deleted) > 2
    assert not session.dir.exists()


def test_a_killed_deletion_is_finished_later(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-DIS-001, NFR-REL-002 (part)
    def half(*_: Any) -> None:
        (session.ws / "a.txt").unlink()
        raise Killed

    with monkeypatch.context() as patched:
        patched.setattr(session_discard, "remove_session_folder", half)
        with pytest.raises(Killed):
            _discard(session)
    _die(session)
    assert main(["apply", session.id]) == ExitCode.PROJECT  # never a half-deleted workspace
    assert not session.dir.exists()


def test_a_full_disk_does_not_stop_it(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-DIS-001
    monkeypatch.setattr(AuditLog, "open", _fail(errno.ENOSPC))
    monkeypatch.setattr(records, "write", _fail(errno.ENOSPC))
    with monkeypatch.context() as patched:
        patched.setattr(session_discard, "remove_session_folder", _fail(errno.EIO))
        assert _discard(session)[0] == ExitCode.CLEANUP
    with pytest.raises(records.BadRecord):  # what is left cannot be applied
        records.read(os.environ, session.id)


def test_without_a_log_it_warns_and_deletes(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-DIS-003
    monkeypatch.setattr(AuditLog, "open", _fail(errno.ENOSPC))
    code, out, err = _discard(session)
    assert (code, out) == (0, "session abc123 was deleted\n")
    assert "warning: the discard could not be written to the audit log\n" in err
    assert not session.dir.exists()
