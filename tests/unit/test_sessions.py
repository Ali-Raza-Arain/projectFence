"""Session records, the project lock and recovery (T4.4). Podman is never called: the sandbox
removal is replaced. Real child processes stand in for a killed ProjectFence run."""

import errno
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from projectfence.audit import AuditLog, log_path
from projectfence.cli import check_command, main
from projectfence.errors import Category, ProjectFenceError
from projectfence.sessions import apply as apply_mod
from projectfence.sessions import lock, records, recovery
from projectfence.sessions.records import BadRecord, Owner, Record, State
from projectfence.system.tracker import Tracker
from projectfence.workspace.copy import create_session_folder

PROJECT = "a" * 64


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


@pytest.fixture
def child() -> Iterator[subprocess.Popen[bytes]]:
    """A live process to stand in for another ProjectFence run."""
    proc = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(60)"])
    yield proc
    proc.kill()
    proc.wait()


def owner_of(proc: subprocess.Popen[bytes]) -> Owner:
    start = records.process_start(proc.pid)
    assert start is not None
    return Owner(proc.pid, start)


def dead_owner() -> Owner:
    proc = subprocess.Popen([sys.executable, "-I", "-c", "pass"])
    owner = owner_of(proc) if records.process_start(proc.pid) else Owner(proc.pid, 1)
    proc.wait()
    return owner


def make_session(environ: Mapping[str, str], state: State, owner: Owner) -> Record:
    session_id = records.new_id(environ)
    path, handle = create_session_folder(environ, session_id)
    handle.release()  # the folder stays, as a real session's would
    (path / "workspace" / "work.txt").write_text("agent work")
    record = Record(session_id, "/project", records.timestamp(), state, owner)
    records.write(environ, record)
    return record


class Removals:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[str] = []
        self.fail = fail

    def __call__(self, session_id: str, environ: Mapping[str, str]) -> None:
        self.calls.append(session_id)
        if self.fail:
            raise ProjectFenceError("left", "remove it", Category.CLEANUP)


# --- records ---------------------------------------------------------------------------------


def test_record_round_trip_is_private(environ: dict[str, str]) -> None:
    # Covers: FR-SES-002, NFR-SEC-006 (part)
    record = make_session(environ, State.CREATING, records.current_owner())
    path = records.sessions_folder(environ) / record.id / "session.json"
    assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600
    assert records.read(environ, record.id) == record
    assert records.SESSION_ID.fullmatch(record.id)


def test_ids_are_random_and_unused(environ: dict[str, str]) -> None:
    # Covers: FR-SES-002
    taken = make_session(environ, State.CREATING, records.current_owner()).id
    ids = {records.new_id(environ) for _ in range(50)}
    assert taken not in ids and len(ids) > 45


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (State.CREATING, State.READY),
        (State.READY, State.RUNNING),
        (State.RUNNING, State.STALE),
        (State.STALE, State.ENDED),
        (State.ENDED, State.DISCARDED),
        (State.APPLYING, State.ENDED),
    ],
)
def test_allowed_state_changes(start: State, end: State) -> None:
    # Covers: FR-SES-004 (helper)
    record = Record("abc123", "/p", "t", start, Owner(1, 1))
    assert record.moved_to(end).state is end


@pytest.mark.parametrize(
    ("start", "end"),
    [(State.ENDED, State.RUNNING), (State.APPLIED, State.ENDED), (State.CREATING, State.RUNNING)],
)
def test_refused_state_changes(start: State, end: State) -> None:
    # Covers: FR-SES-004 (helper)
    with pytest.raises(ValueError):
        Record("abc123", "/p", "t", start, Owner(1, 1)).moved_to(end)


def test_ending_sets_the_end_time() -> None:
    # Covers: FR-SES-004 (helper)
    now = datetime(2026, 12, 14, 10, 0, 5, 123, tzinfo=UTC)
    record = Record("abc123", "/p", "t", State.RUNNING, Owner(1, 1))
    assert record.moved_to(State.ENDED, now=now).ended == "2026-12-14T10:00:05Z"


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"{",
        b"[]",
        b'{"id": "abc123"}',
        b'{"format": 2}',
        b"\xff",
        b"[" * 100_000,
        b'{"id": "abc123", "project_root": "/p", "created": "t", "state": "ended",'
        b' "owner": {"pid": 1e999, "start": 1}}',
    ],
)
def test_bad_records_are_refused(raw: bytes) -> None:
    # Covers: FR-SES-004 (helper)
    with pytest.raises(BadRecord):
        records.decode(raw, "abc123")


def test_a_record_of_another_format_is_refused(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004 (helper)
    record = make_session(environ, State.ENDED, records.current_owner())
    raw = records.encode(record).replace(b'"format": 1', b'"format": 2')
    assert raw != records.encode(record)
    with pytest.raises(BadRecord):
        records.decode(raw, record.id)


def test_reading_an_id_that_is_not_one_is_refused(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004 (helper)
    record = replace(make_session(environ, State.ENDED, records.current_owner()), id="NOT-ID")
    folder = records.sessions_folder(environ) / "NOT-ID"
    folder.mkdir(mode=0o700)
    (folder / "session.json").write_bytes(records.encode(record))
    with pytest.raises(BadRecord):
        records.read(environ, "NOT-ID")


def test_record_for_another_id_is_refused(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004 (helper)
    record = make_session(environ, State.CREATING, records.current_owner())
    raw = records.encode(record)
    with pytest.raises(BadRecord):
        records.decode(raw, "zzz999")


def test_owner_is_pid_and_start_time(child: subprocess.Popen[bytes]) -> None:
    # Covers: FR-SES-004
    owner = owner_of(child)
    assert records.owner_alive(owner)
    assert not records.owner_alive(Owner(owner.pid, owner.start + 1))  # a reused PID
    assert records.owner_alive(records.current_owner())
    child.kill()
    child.wait()
    assert not records.owner_alive(owner)


def test_process_start_reads_after_the_last_parenthesis(tmp_path: Path) -> None:
    # Covers: FR-SES-004 (helper)
    script = tmp_path / "odd ) name"
    script.write_text("import time; time.sleep(30)")
    proc = subprocess.Popen([sys.executable, "-I", str(script)])
    try:
        assert records.process_start(proc.pid) == records.process_start(proc.pid) is not None
    finally:
        proc.kill()
        proc.wait()


# --- the lock --------------------------------------------------------------------------------


def test_second_lock_in_the_same_project_is_refused(environ: dict[str, str]) -> None:
    # Covers: FR-SES-007
    tracker = Tracker()
    first = lock.acquire(environ, PROJECT, tracker=tracker)
    with pytest.raises(ProjectFenceError) as caught:
        lock.acquire(environ, PROJECT, tracker=tracker)
    assert caught.value.exit_code == 7
    other = lock.acquire(environ, "b" * 64, tracker=tracker)  # another project is fine
    first.release()
    lock.acquire(environ, PROJECT, tracker=tracker).release()
    other.release()
    path = Path(environ["XDG_DATA_HOME"]) / "projectfence" / "locks" / PROJECT
    assert stat.S_IMODE(os.lstat(path).st_mode) == 0o600


def test_lock_held_by_another_process_and_dropped_when_it_dies(
    environ: dict[str, str], tmp_path: Path
) -> None:
    # Covers: FR-SES-007, FR-SES-004 (part)
    lock.acquire(environ, PROJECT, tracker=Tracker()).release()  # creates the file
    path = Path(environ["XDG_DATA_HOME"]) / "projectfence" / "locks" / PROJECT
    script = (
        "import fcntl, os, sys, time\n"
        f"fd = os.open({str(path)!r}, os.O_RDWR)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
        "print('held', flush=True)\n"
        "time.sleep(60)\n"
    )
    holder = subprocess.Popen([sys.executable, "-I", "-c", script], stdout=subprocess.PIPE)
    try:
        assert holder.stdout is not None and holder.stdout.readline() == b"held\n"
        with pytest.raises(ProjectFenceError) as caught:
            lock.acquire(environ, PROJECT, tracker=Tracker())
        assert caught.value.category is Category.REFUSED
        holder.send_signal(signal.SIGKILL)  # killed: no cleanup at all
        holder.wait()
        lock.acquire(environ, PROJECT, tracker=Tracker()).release()
    finally:
        holder.kill()
        holder.wait()


def test_lock_is_not_inherited_and_released_by_teardown(environ: dict[str, str]) -> None:
    # Covers: FR-SES-007, NFR-REL-001 (part)
    tracker = Tracker()
    held = lock.acquire(environ, PROJECT, tracker=tracker)
    assert held._fd is not None and not os.get_inheritable(held._fd)
    assert tracker.teardown() == []
    assert not held.held
    lock.acquire(environ, PROJECT, tracker=tracker).release()


def test_a_link_in_place_of_the_lock_is_refused(environ: dict[str, str], tmp_path: Path) -> None:
    # Covers: FR-SES-007, TH-14 (part)
    lock.acquire(environ, PROJECT, tracker=Tracker()).release()
    path = Path(environ["XDG_DATA_HOME"]) / "projectfence" / "locks" / PROJECT
    path.unlink()
    (tmp_path / "elsewhere").write_text("a file that could be locked")
    path.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(ProjectFenceError) as caught:
        lock.acquire(environ, PROJECT, tracker=Tracker())
    assert caught.value.category is Category.ENVIRONMENT


# --- recovery --------------------------------------------------------------------------------


def test_killed_run_is_recovered_and_its_workspace_kept(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004, TH-19 (part)
    record = make_session(environ, State.RUNNING, dead_owner())
    removals = Removals()
    report = recovery.recover(environ, remove=removals)
    assert report.recovered == [record.id] and removals.calls == [record.id]
    after = records.read(environ, record.id)
    assert after.state is State.ENDED and after.ended is not None
    workspace = records.sessions_folder(environ) / record.id / "workspace"
    assert (workspace / "work.txt").read_text() == "agent work"
    assert recovery.recover(environ, remove=removals).recovered == []  # nothing twice


@pytest.mark.parametrize("state", [State.RUNNING, State.STALE])
def test_a_recovery_is_in_the_audit_log(environ: dict[str, str], state: State) -> None:
    # Covers: FR-SES-004, FR-AUD-001 (part)
    record = make_session(environ, state, dead_owner())
    recovery.recover(environ, remove=Removals())
    (line,) = log_path(record.id, environ).read_text().splitlines()
    assert json.loads(line)["event"] == "session.recovered"


def logged(environ: Mapping[str, str], session_id: str) -> list[dict[str, str]]:
    lines = log_path(session_id, environ).read_text().splitlines()
    return [{k: v for k, v in json.loads(x).items() if k not in ("ts", "session")} for x in lines]


@pytest.mark.parametrize("state", [State.CREATING, State.READY])
def test_a_killed_setup_is_in_its_log_once(environ: dict[str, str], state: State) -> None:
    # Covers: FR-SES-004, FR-AUD-001 (part)
    record = make_session(environ, state, dead_owner())
    unlogged = make_session(environ, state, dead_owner())  # killed before it had a log
    failed = make_session(environ, State.FAILED, dead_owner())  # its log already says so
    for item in (record, failed):
        AuditLog.open(item.id, environ).close()
    recovery.recover(environ, remove=Removals())
    recovery.recover(environ, remove=Removals())
    assert logged(environ, record.id) == [{"event": "session.recovered"}]
    assert logged(environ, failed.id) == []
    assert not log_path(unlogged.id, environ).exists()


@pytest.mark.parametrize("state", [State.READY, State.FAILED, State.RUNNING, State.STALE])
def test_a_sandbox_the_recovery_cannot_remove_is_logged(
    environ: dict[str, str], state: State
) -> None:
    # Covers: FR-AUD-001 (part), NFR-REL-001 (part)
    record = make_session(environ, state, dead_owner())
    recovery.recover(environ, remove=Removals(fail=True))
    failed = {"event": "cleanup.failed", "resource": "sandbox", "error": "ProjectFenceError"}
    assert logged(environ, record.id) == [failed]


@pytest.mark.parametrize("state", [State.CREATING, State.APPLIED, State.DISCARDED])
def test_a_folder_the_recovery_cannot_remove_is_logged(
    environ: dict[str, str], state: State, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-AUD-001 (part)
    def fail(environ: Mapping[str, str], session_id: str) -> None:
        raise PermissionError("obviously-fake message text")

    record = make_session(environ, state, dead_owner())
    monkeypatch.setattr(recovery, "remove_session_folder", fail)
    assert recovery.recover(environ, remove=Removals()).left == [record.id]
    left = {"event": "cleanup.failed", "resource": "session folder", "error": "PermissionError"}
    assert logged(environ, record.id) == [left]


def test_a_log_that_cannot_be_written_stops_no_recovery(
    environ: dict[str, str], tmp_path: Path
) -> None:
    # Covers: FR-SES-004
    (tmp_path / "state").write_text("not a folder")
    record = make_session(environ, State.RUNNING, dead_owner())
    assert recovery.recover(environ, remove=Removals()).recovered == [record.id]


def test_live_sessions_are_never_touched(
    environ: dict[str, str], child: subprocess.Popen[bytes]
) -> None:
    # Covers: FR-SES-004, NFR-REL-004
    owner = owner_of(child)
    states = (State.CREATING, State.READY, State.RUNNING, State.FAILED)  # failed: in teardown
    ids = [make_session(environ, state, owner).id for state in states]
    make_session(environ, State.ENDED, dead_owner())  # ended: nothing to do, whoever owned it
    removals = Removals()
    report = recovery.recover(environ, remove=removals)
    assert report == recovery.Report() and removals.calls == []
    assert [records.read(environ, i).state for i in ids] == list(states)


def test_failed_and_stuck_setups_are_removed(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004
    failed = make_session(environ, State.CREATING, dead_owner())
    records.write(environ, failed.moved_to(State.FAILED))
    creating = make_session(environ, State.CREATING, dead_owner())
    ready = make_session(environ, State.READY, dead_owner())
    removals = Removals()
    report = recovery.recover(environ, remove=removals)
    assert sorted(report.cleaned) == sorted([failed.id, creating.id, ready.id])
    # podman only where containers can be: a stuck `ready`, or a `failed` killed in its teardown
    assert sorted(removals.calls) == sorted([failed.id, ready.id])
    assert records.session_ids(environ) == []


def test_removal_failure_keeps_stale_and_retries(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004, NFR-REL-001 (part)
    record = make_session(environ, State.RUNNING, dead_owner())
    report = recovery.recover(environ, remove=Removals(fail=True))
    assert report.left == [record.id]
    assert records.read(environ, record.id).state is State.STALE
    assert recovery.recover(environ, remove=Removals()).recovered == [record.id]
    assert records.read(environ, record.id).state is State.ENDED


def plant_gateway_folder(runtime: Path, session_id: str) -> Path:
    folder = runtime / "projectfence" / session_id
    folder.mkdir(parents=True, mode=0o700)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(folder / "gw.sock"))  # closing leaves the file, as a SIGKILL does
    return folder


@pytest.mark.parametrize("state", [State.CREATING, State.READY, State.RUNNING, State.STALE])
def test_the_gateway_folder_of_a_killed_session_is_removed(
    environ: dict[str, str], state: State
) -> None:
    # Covers: NFR-REL-002 (part), FR-SES-004
    with tempfile.TemporaryDirectory(prefix="pf") as short:  # a socket path fits 107 bytes
        environ["XDG_RUNTIME_DIR"] = short
        killed = make_session(environ, state, dead_owner())
        live = make_session(environ, State.RUNNING, records.current_owner())
        folder = plant_gateway_folder(Path(short), killed.id)
        kept = plant_gateway_folder(Path(short), live.id)
        assert recovery.recover(environ, remove=Removals()).left == []
        assert not folder.exists()
        assert (kept / "gw.sock").exists()  # a live session's socket is never touched


def test_gateway_cleanup_follows_no_link_and_deletes_only_a_socket(
    environ: dict[str, str],
) -> None:
    # Covers: NFR-REL-002 (part)
    with tempfile.TemporaryDirectory(prefix="pf") as short:  # a socket path fits 107 bytes
        _check_gateway_cleanup_is_careful(environ, Path(short))


def _check_gateway_cleanup_is_careful(environ: dict[str, str], tmp_path: Path) -> None:
    environ["XDG_RUNTIME_DIR"] = str(tmp_path)
    target = plant_gateway_folder(tmp_path, "target")  # a real socket behind the link
    linked = make_session(environ, State.RUNNING, dead_owner())
    (tmp_path / "projectfence" / linked.id).symlink_to(target)
    filled = make_session(environ, State.RUNNING, dead_owner())
    (tmp_path / "projectfence" / filled.id).mkdir()
    (tmp_path / "projectfence" / filled.id / "gw.sock").write_text("not a socket")
    report = recovery.recover(environ, remove=Removals())
    assert sorted(report.left) == sorted([linked.id, filled.id])
    assert (target / "gw.sock").exists()
    assert (tmp_path / "projectfence" / filled.id / "gw.sock").read_text() == "not a socket"


def test_a_failed_session_is_kept_until_its_containers_are_gone(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004, NFR-REL-002 (part)
    record = make_session(environ, State.FAILED, dead_owner())
    assert recovery.recover(environ, remove=Removals(fail=True)).left == [record.id]
    assert records.session_ids(environ) == [record.id]  # so the next command can try again
    assert recovery.recover(environ, remove=Removals()).cleaned == [record.id]


def test_unreadable_record_is_reported_and_kept(environ: dict[str, str]) -> None:
    # Covers: FR-SES-004
    record = make_session(environ, State.RUNNING, dead_owner())
    path = records.sessions_folder(environ) / record.id / "session.json"
    path.write_text("{ half")
    report = recovery.recover(environ, remove=Removals())
    assert report.unreadable == [record.id]
    assert path.read_text() == "{ half"
    assert recovery.messages(report) == [
        f"warning: session {record.id}: its record cannot be read; left as is"
    ]


def test_recovery_message() -> None:
    # Covers: FR-SES-004
    assert recovery.messages(recovery.Report(recovered=["k3f9qa"])) == [
        "recovered session k3f9qa: ProjectFence was stopped; its sandbox was removed",
        "  the workspace is kept: review it with 'projectfence review k3f9qa'",
    ]


# --- the CLI: every command recovers, `check` does not -------------------------------------


def test_a_signal_during_the_recovery_stops_the_command(
    environ: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-003, FR-SES-004
    record = make_session(environ, State.RUNNING, dead_owner())
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(recovery, "remove_sandbox", lambda *_: os.kill(os.getpid(), signal.SIGINT))
    assert main(["list", "--all"]) == 130
    captured = capsys.readouterr()
    assert captured.out == "" and "interrupted by SIGINT" in captured.err
    assert records.read(environ, record.id).state is State.STALE  # the next command tries again


def test_next_command_recovers_but_check_does_not(
    environ: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    # Covers: FR-SES-004, FR-ENV-003
    for key, value in environ.items():
        monkeypatch.setenv(key, value)
    removals = Removals()
    monkeypatch.setattr(recovery, "remove_sandbox", removals)
    record = make_session(environ, State.RUNNING, dead_owner())
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(check_command, "prerequisites", lambda env, **kwargs: [])
    main(["check"])
    assert records.read(environ, record.id).state is State.RUNNING and removals.calls == []
    capsys.readouterr()
    assert main(["logout", "--yes"]) == 0
    assert records.read(environ, record.id).state is State.ENDED
    assert f"recovered session {record.id}" in capsys.readouterr().err
    assert removals.calls == [record.id]


@pytest.mark.parametrize("state", [State.CREATING, State.READY, State.RUNNING, State.STALE])
def test_a_gateway_folder_the_recovery_cannot_remove_is_logged(
    environ: dict[str, str], state: State, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-AUD-001 (part), NFR-REL-001 (part)
    def fail(environ: Mapping[str, str], session_id: str) -> None:
        raise PermissionError("obviously-fake message text")

    record = make_session(environ, state, dead_owner())
    monkeypatch.setattr(recovery, "remove_leftover", fail)
    assert recovery.recover(environ, remove=Removals()).left == [record.id]
    left = {"event": "cleanup.failed", "resource": "gateway folder", "error": "PermissionError"}
    assert logged(environ, record.id) == [left]


def test_an_applied_project_is_not_a_failure_because_of_the_log(
    environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-AUD-001 (part)
    def full(fd: int, data: bytes) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr("projectfence.audit.write_all", full)
    with AuditLog.open("abc123", environ) as audit:
        apply_mod.log(audit, "apply.done", files=1)
        with pytest.raises(OSError, match="full"):  # control: the disk is full
            audit.write("apply.done", files=1)
