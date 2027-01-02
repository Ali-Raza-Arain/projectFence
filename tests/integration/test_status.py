"""``projectfence status`` (T7.4): real records, log, baseline and workspace; no container."""

import io
import json
import os
import signal
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from projectfence.audit import AuditLog, log_path
from projectfence.cli import main
from projectfence.cli.status_command import fit, render, show
from projectfence.policy.approval import project_id
from projectfence.sessions import lock, records, status
from projectfence.sessions.network import Blocked
from projectfence.sessions.records import Owner, Record, State
from projectfence.sessions.status import BlockedLog, Snapshot, Watcher
from projectfence.system.tracker import Tracker
from projectfence.workspace.baseline import create_repositories
from projectfence.workspace.copy import create_session_folder
from projectfence.workspace.live import LiveChange, LiveKind, Look
from support.repos import new_repo
from support.terminals import converse

SID = "k3f9qa"
NOW = datetime(2027, 1, 2, 15, 30, tzinfo=UTC)
NOTHING = Blocked(0, (), 0)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = new_repo(tmp_path / "repo")
    monkeypatch.chdir(path)
    return path


def session(
    repo: Path, state: State = State.RUNNING, owner: Owner | None = None, sid: str = SID
) -> Path:
    folder, handle = create_session_folder(os.environ, sid)
    handle.release()
    (folder / "workspace").mkdir(exist_ok=True)
    (folder / "workspace" / "a.txt").write_text("one\n")
    create_repositories(folder)
    owner = owner or records.current_owner()
    records.write(os.environ, Record(sid, str(repo), records.timestamp(), state, owner))
    with AuditLog.open(sid, os.environ) as log:
        log.write("net.allow", host="api.anthropic.com", port=443)
        log.write("net.block", host="pypi.org", port=443, reason="not_allowed")
        log.write("net.block", ip="10.0.0.1", port=443, reason="ip_literal")
        log.write("net.block", host="pypi.org", port=443, reason="not_allowed")
    return folder


def test_status_prints_once_without_a_terminal(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-009
    work = session(repo) / "workspace"
    (work / "a.txt").write_text("uno\n")
    (work / "bad\x1b[2Jname").write_text("FAKE CONTENT")
    with_lock = lock.acquire(os.environ, project_id(repo), tracker=Tracker())  # as run does
    before = records.read(os.environ, SID)
    assert main(["status"]) == 0
    with_lock.release()
    out, err = capsys.readouterr()
    assert err == "" and "FAKE CONTENT" not in out and "\x1b" not in out
    assert out == (
        f"session {SID} · running for less than a minute\n"
        "1 changed · 1 added · 0 deleted · 3 network attempts blocked\n"
        "\n"
        "  changed  a.txt\n"
        "  added    bad\\x1b[2Jname\n"
        "\n"
        "blocked: pypi.org (2), 10.0.0.1 (1)\n"
        "This is a snapshot, and it counts files that git ignores too.\n"
        f"After the session, the exact changes: projectfence review {SID}\n"
    )
    assert records.read(os.environ, SID) == before


@pytest.mark.parametrize("state", [None, State.ENDED, State.RUNNING])
def test_without_a_running_session_it_says_so(
    repo: Path, state: State | None, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-009, FR-SES-004 (part)
    if state is not None:
        session(repo, state, Owner(2**22 + 1, 1))  # its ProjectFence is gone
    assert main(["status"]) == 4
    out, err = capsys.readouterr()
    assert out == "" and err.startswith("error: no running session for this project\n")
    if state is not None:
        assert records.read(os.environ, SID).state is state  # status recovers nothing


def test_a_starting_session_and_another_projects_session(
    repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-009
    session(tmp_path / "other", sid="zzzzzz")
    assert main(["status"]) == 4
    assert "no running session" in capsys.readouterr().err
    session(repo, State.CREATING)
    assert main(["status"]) == 4
    assert f"session {SID} is still starting" in capsys.readouterr().err


def test_the_live_view_ends_with_the_session(repo: Path) -> None:
    # Covers: FR-SES-009
    folder = session(repo)
    record = records.read(os.environ, SID)
    out = io.StringIO()
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(seconds)
        (folder / "workspace" / f"new{len(slept)}").write_text("")
        if len(slept) == 2:
            records.write(os.environ, record.moved_to(State.ENDED))

    show(Watcher(os.environ, record), out, live=True, sleep=sleep)
    live, last = out.getvalue().split("\x1b[?1049l")
    assert slept == [2.0, 2.0] and live.startswith("\x1b[?1049h")
    assert "no changes yet" in live and "added    new1" in live and "new2" not in live
    assert last.startswith(f"session {SID} · ended\n") and "added    new2" in last
    assert f"The exact changes: projectfence review {SID}" in last


def test_a_session_that_is_removed_meanwhile(repo: Path) -> None:
    # Covers: FR-SES-009
    folder = session(repo)
    record = records.read(os.environ, SID)
    out = io.StringIO()
    show(
        Watcher(os.environ, record),
        out,
        live=True,
        sleep=lambda _: (folder / "session.json").unlink(),
    )
    assert "\x1b[?25h\x1b[?1049l" in out.getvalue()
    watcher, out = Watcher(os.environ, record), io.StringIO()
    show(watcher, out, live=False)
    assert out.getvalue() == "the session has ended, and its workspace is gone\n"


def test_ctrl_c_ends_only_status_and_gives_the_screen_back(repo: Path) -> None:
    # Covers: FR-SES-009
    session(repo)

    def start(side: int) -> "subprocess.Popen[bytes]":
        process = subprocess.Popen(
            [sys.executable, "-m", "projectfence", "status"],
            cwd=repo,
            env={**os.environ, "TERM": "xterm"},
            stdin=side,
            stdout=side,
            stderr=side,
            start_new_session=True,
        )
        threading.Timer(1.5, lambda: process.send_signal(signal.SIGINT)).start()
        return process

    code, seen = converse(start)
    assert code == 130
    assert seen.index(b"\x1b[?1049h") < seen.index(b"running for") < seen.index(b"\x1b[?1049l")
    assert seen.index(b"\x1b[?1049l") < seen.index(b"interrupted by SIGINT")
    assert records.read(os.environ, SID).state is State.RUNNING


def test_the_list_fits_the_terminal() -> None:
    # Covers: FR-SES-009
    record = Record(SID, "/p", "2027-01-02T13:18:00Z", State.RUNNING, Owner(1, 1))
    changes = tuple(LiveChange(LiveKind.ADDED, f"f{n:04}") for n in range(1000))
    look = Look((*changes, LiveChange(LiveKind.ADDED, "node_modules/", 12341)), 2, True)
    lines = render(Snapshot(record, look, NOTHING, True), NOW, 24)
    assert len(lines) == 23 and lines[0].endswith("running for 2 h 12 min")
    shown = [line for line in lines if line.startswith("  added")]
    assert f"  +{1001 - len(shown)} more" in lines
    assert "0 changed · 13,341 added · 0 deleted · 0 network attempts blocked" in lines
    assert any("could not be read" in line for line in lines)
    assert any("not complete" in line for line in lines)
    full = render(Snapshot(record, look, NOTHING, True), NOW)
    assert "  added    node_modules/  (12,341 files)" in full and len(full) > 1000
    assert fit("abc", 2) == "ab" and fit("日本語", 5) == "日本" and fit("abc", 3) == "abc"


def test_the_log_is_read_on_from_where_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SES-009
    path = tmp_path / "log.jsonl"
    line = json.dumps({"event": "net.block", "host": "a.example"}).encode() + b"\n"
    path.write_bytes(line + line[:10])
    log = BlockedLog(path)
    assert log.read().total == 1  # half a line waits for its other half
    with path.open("ab") as handle:
        handle.write(line[10:] + b"not json\n[]\n")
    assert log.read() == Blocked(2, (("a.example", 2),), 0)
    monkeypatch.setattr(status, "MAX_BLOCKED_HOSTS", 1)
    with path.open("ab") as handle:
        handle.write(line.replace(b"a.example", b"b.example"))
    assert log.read() == Blocked(3, (("a.example", 2),), 0, 1)


def test_a_missing_log_is_an_error_and_not_an_empty_list(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-009
    session(repo)
    log_path(SID, os.environ).unlink()
    assert main(["status"]) == 5
    assert "the log of session" in capsys.readouterr().err


def test_time_is_never_negative() -> None:
    # Covers: FR-SES-009
    later = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
    record = Record(SID, "/p", records.timestamp(later), State.RUNNING, Owner(1, 1))
    lines = render(Snapshot(record, Look(()), NOTHING, True), datetime.now(UTC))
    assert lines[0].endswith("running for less than a minute")
