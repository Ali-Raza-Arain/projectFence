"""T4.6: ``projectfence list`` (real git, temporary repositories, fake session records)."""

import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.cli import main
from projectfence.errors import ExitCode
from projectfence.sessions import records
from projectfence.sessions.records import Record, State
from projectfence.system.git import git
from projectfence.workspace.copy import create_session_folder


@pytest.fixture(autouse=True)
def karachi(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A fixed local time zone, five hours ahead of UTC."""
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "PKT-5")
        time.tzset()
        yield
    time.tzset()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(["init", "-q"], cwd=path)
    return path


def _session(
    session_id: str,
    project: Path | str,
    created: str,
    state: State = State.ENDED,
    changed: int | None = None,
) -> None:
    _, handle = create_session_folder(os.environ, session_id)
    handle.release()
    owner = records.current_owner()  # alive, so recovery leaves the session alone
    record = Record(session_id, str(project), created, state, owner, changed_files=changed)
    records.write(os.environ, record)


def _list(
    where: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *args: str,
) -> tuple[int, str, str]:
    monkeypatch.chdir(where)
    code = main(["list", *args])
    out, err = capsys.readouterr()
    return code, out, err


def test_list_shows_this_projects_sessions_newest_first(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-006
    _session("zzzzz1", repo, "2026-12-14T04:20:00Z", changed=12)
    _session("aaaaa2", repo, "2026-12-15T20:03:59Z", State.RUNNING)  # next day in local time
    _session("mmmmm3", repo, "2026-12-15T09:03:00Z", changed=-1)  # could not be counted
    _session("other4", tmp_path, "2026-12-16T09:03:00Z", changed=1)
    golden = (
        "ID      STARTED           STATE    CHANGED\n"
        "aaaaa2  2026-12-16 01:03  running        -\n"
        "mmmmm3  2026-12-15 14:03  ended          -\n"
        "zzzzz1  2026-12-14 09:20  ended         12\n"
    )
    assert _list(repo, monkeypatch, capsys) == (ExitCode.OK, golden, "")
    subfolder = repo / "src"
    subfolder.mkdir()
    assert _list(subfolder, monkeypatch, capsys) == (ExitCode.OK, golden, "")


def test_list_all_shows_every_project_and_missing_ones(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-006, FR-REV-007 (part)
    _session("k3f9qa", repo, "2026-12-15T09:03:00Z", changed=3)
    _session("p81xzc", tmp_path / "gone\x1b[2J\nx", "2026-12-14T04:20:00Z", changed=0)
    outside = tmp_path / "outside"  # no git repository is needed
    outside.mkdir()
    golden = (
        "ID      STARTED           STATE  CHANGED  PROJECT\n"
        f"k3f9qa  2026-12-15 14:03  ended        3  {repo}\n"
        f"p81xzc  2026-12-14 09:20  ended        0  {tmp_path}/gone\\x1b[2J\\nx (missing)\n"
    )
    assert _list(outside, monkeypatch, capsys, "--all") == (ExitCode.OK, golden, "")


def test_a_file_in_place_of_the_project_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-006
    (tmp_path / "file").write_text("x")
    _session("k3f9qa", tmp_path / "file", "2026-12-15T09:03:00Z")
    assert _list(tmp_path, monkeypatch, capsys, "--all")[1].endswith("/file (missing)\n")


def test_a_project_that_cannot_be_reached_is_not_called_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-006
    closed = tmp_path / "closed"
    (closed / "project").mkdir(parents=True)
    _session("k3f9qa", closed / "project", "2026-12-15T09:03:00Z")
    closed.chmod(0)
    try:
        out = _list(tmp_path, monkeypatch, capsys, "--all")[1]
    finally:
        closed.chmod(0o700)
    assert out.endswith("/closed/project\n")


def test_nothing_to_list_keeps_stdout_empty(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-006
    none_here = (ExitCode.OK, "", "no kept sessions for this project\n")
    assert _list(repo, monkeypatch, capsys) == none_here
    assert _list(repo, monkeypatch, capsys, "--all") == (ExitCode.OK, "", "no kept sessions\n")


def test_list_outside_a_repository_is_a_project_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-WS-001
    code, out, err = _list(tmp_path, monkeypatch, capsys)
    assert (code, out) == (ExitCode.PROJECT, "")
    assert err.startswith("error: the current folder is not inside a git repository\n")


@pytest.mark.parametrize(
    ("field", "value"),
    [("created", "\x1b[2J"), ("created", "2026-1-2T03:04:05Z"), ("changed_files", "\x1b[2J")],
)
def test_a_damaged_record_is_reported_once_and_left_out(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    field: str,
    value: str,
) -> None:
    # Covers: FR-SES-006
    _session("good11", repo, "2026-12-15T09:03:00Z", changed=3)
    _session("bad222", repo, "2026-12-15T09:03:00Z", changed=3)
    path = records.sessions_folder(os.environ) / "bad222" / records.RECORD
    data = json.loads(path.read_text())
    path.write_text(json.dumps(data | {field: value}))
    code, out, err = _list(repo, monkeypatch, capsys)
    assert code == ExitCode.OK
    assert "good11" in out and "bad222" not in out
    assert err == "warning: session bad222: its record cannot be read; left as is\n"


def test_an_unreadable_sessions_folder_is_an_environment_error(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-SES-006 (part)
    folder = records.sessions_folder(os.environ)
    folder.parent.mkdir(parents=True)
    folder.write_text("not a folder")
    code, out, err = _list(repo, monkeypatch, capsys)
    assert (code, out) == (ExitCode.ENVIRONMENT, "")
    assert "error: the sessions folder cannot be read (Not a directory)\n" in err
