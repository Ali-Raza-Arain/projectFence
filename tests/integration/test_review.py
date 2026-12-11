"""T5.2: ``projectfence review`` (real git, prepared sessions, a fake pager)."""

import io
import json
import os
import shutil
import signal
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.audit import log_path
from projectfence.cli import main
from projectfence.cli.review_command import review
from projectfence.errors import ExitCode, Interrupted, ProjectFenceError
from projectfence.policy import FILE_NAME
from projectfence.sessions import records
from projectfence.sessions.records import State
from projectfence.system.run import page
from projectfence.system.signals import SignalGuard
from projectfence.system.tracker import TRACKER
from support.workspaces import Session, sample_project

ESC = "\x1b"


@pytest.fixture(autouse=True)
def clean_tracker(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv("PAGER", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    yield
    TRACKER.teardown()


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Session:
    made = Session(sample_project(tmp_path), os.environ)
    made.record()
    monkeypatch.chdir(made.root)
    return made


def _review(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, str, str]:
    code = main(["review", *args])
    out, err = capsys.readouterr()
    return code, out, err


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _on_terminal(session: Session, pager: str | None, *, stat: bool = False) -> tuple[str, str]:
    out, err = Terminal(), io.StringIO()
    environ = {**os.environ, "TERM": "xterm"}
    if pager is not None:
        environ["PAGER"] = pager
    assert review(session.id, stat=stat, environ=environ, out=out, err=err) == ExitCode.OK
    return out.getvalue(), err.getvalue()


def _fake_pager(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "my pager"
    path.write_text(f"#!{sys.executable}\n{body}\n")
    path.chmod(0o755)
    return path


# --- Output ---------------------------------------------------------------------------------------


def test_the_whole_review(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: FR-REV-001, FR-REV-002, FR-REV-004, FR-REV-005, FR-REV-006
    ws = session.ws
    (ws / "a.txt").write_text('one\nprint("\\n")\n')
    (ws / ".envrc").write_text("export A=1\n")
    (ws / "gone.txt").unlink()
    (ws / "src/app.py").rename(ws / "src/main.py")
    (ws / "run.sh").chmod(0o755)
    (ws / "logo.bin").write_bytes(b"\0" * 2048)
    (ws / "link").unlink()
    (ws / "link").symlink_to("run.sh")
    (ws / "x.pem").write_text("FAKE\n")
    (ws / "out").mkdir()
    (ws / "out/o").write_text("o\n")
    summary = f"""\
session abc123 · project {session.root}
8 files changed · 4 lines added · 3 removed

  added    .envrc                     +1 -0
  changed  a.txt                      +1 -1
  deleted  gone.txt                   +0 -1
  changed  link                       link -> run.sh
  changed  logo.bin                   binary, 2.0 KiB
  changed  run.sh                     +0 -0, now executable
  renamed  src/app.py => src/main.py  +0 -0
  added    x.pem                      +1 -0

look closely: these files can run code later, or steer agents:
  .envrc  runs when you cd into the folder (direnv)

build files and scripts can run code too, when you use them

warning: apply will refuse this change set:
  x.pem  excluded by the policy

left out because git ignores them (apply never copies them):
  out/
"""
    diff = """
diff --git a/.envrc b/.envrc
new file mode 100644
--- /dev/null
+++ b/.envrc
@@ -0,0 +1 @@
+export A=1

diff --git a/a.txt b/a.txt
--- a/a.txt
+++ b/a.txt
@@ -1,2 +1,2 @@
 one
-two
+print("\\n")

diff --git a/gone.txt b/gone.txt
deleted file mode 100644
--- a/gone.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye

diff --git a/link b/link
--- a/link
+++ b/link
-link -> a.txt
+link -> run.sh

diff --git a/logo.bin b/logo.bin
binary, 2.0 KiB

diff --git a/run.sh b/run.sh
old mode 100644
new mode 100755

diff --git a/src/app.py b/src/main.py
similarity index 100%
rename from src/app.py
rename to src/main.py

diff --git a/x.pem b/x.pem
new file mode 100644
--- /dev/null
+++ b/x.pem
@@ -0,0 +1 @@
+FAKE
"""
    assert _review(capsys) == (ExitCode.OK, summary + diff, "")
    assert _review(capsys, "--stat", "ab") == (ExitCode.OK, summary, "")


def test_no_changes(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _review(capsys)
    assert code == ExitCode.OK
    assert out == f"session abc123 · project {session.root}\nno changes\n"


def test_a_policy_problem_is_shown_without_a_path(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-REV-005
    (session.root / FILE_NAME).write_text("nonsense\n")
    _, out, _ = _review(capsys)
    assert out.endswith(
        "warning: apply will refuse this change set:\n  the current policy file is not valid\n"
    )


def test_many_ignored_files_are_counted_not_listed(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    for number in range(25):
        (session.ws / f"{number:02}.log").write_text("x\n")
    lines = _review(capsys)[1].splitlines()
    assert lines[-2:] == ["  19.log", "  +5 more"]


# --- Hostile text ---------------------------------------------------------------------------------


def test_nothing_from_the_workspace_reaches_the_terminal_raw(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-REV-007, TH-12
    ws = session.ws
    evil = f"{ESC}[2J\r\x9b\u202e\u200b\x07"
    (ws / f"n{evil}\nwarning: fake").write_text("x\n")
    (ws / os.fsdecode(b"raw\xff")).write_text("x\n")
    (ws / "a.txt").write_bytes(f"one\n{evil}\n".encode() + b"\xff\xfe\n")
    (ws / "src/app.py").write_text(f"@@ -1 +1 @@ {evil}\n" * 30)
    (ws / "link").unlink()
    (ws / "link").symlink_to(f"t{evil}\nfake")
    (ws / "out").mkdir()
    (ws / f"{ESC}c.log").write_text("x\n")
    code, out, err = _review(capsys)
    assert code == ExitCode.OK and err == ""
    for char in (ESC, "\r", "\x9b", "\u202e", "\u200b", "\x07", "\udcff"):
        assert char not in out
    assert not any(line.startswith(("warning: fake", "fake")) for line in out.splitlines())
    assert "+\\x1b[2J\\r\\x9b\\u202e\\u200b\\x07\n+\\udcff\\udcfe\n" in out


def test_hidden_characters_are_named_in_the_summary(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-REV-007, TH-12
    (session.ws / "a.txt").write_text("one\nif user\u200b:\n")
    (session.ws / "text.py").write_text('"\\u200b"\n')  # literal text, not hidden
    (session.ws / "dos.txt").write_bytes(b"x\r\n")
    (session.ws / "tab.txt").write_text("\té\n")
    _, out, _ = _review(capsys, "--stat")
    assert "invisible or control characters in added lines" in out
    after = out.split("shown as")[1].splitlines()
    assert after[1:] == ["  a.txt"]


def test_a_file_cannot_fake_a_header_or_hide_behind_one(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: TH-12
    fake = (
        "diff --git a/x b/x\nindex 0..1 120000\nBinary files a and b differ\n"
        "\\ No newline\n@@ -1 @@\n"
    )
    (session.ws / "n.txt").write_text(fake)
    (session.ws / ".gitattributes").write_text("* -diff\n")
    _, out, _ = _review(capsys)
    for line in fake.splitlines():
        assert f"\n+{line}\n" in out


# --- Pager ----------------------------------------------------------------------------------------


def test_the_pager_gets_summary_and_diff_and_the_summary_stays(
    session: Session, tmp_path: Path
) -> None:
    # Covers: FR-REV-006
    (session.ws / "a.txt").write_text("one\nx\n")
    seen = tmp_path / "seen"
    pager = _fake_pager(
        tmp_path,
        "import os, sys, json\n"
        "found = [sys.argv[1:], sorted(os.environ), sys.stdin.read()]\n"
        f"json.dump(found, open({str(seen)!r}, 'w'))",
    )
    os.environ["PF_TEST_SECRET"] = "x"  # noqa: S105 - not a secret
    try:
        out, err = _on_terminal(session, f"'{pager}' -x '$(touch {tmp_path}/shell)' ; true")
    finally:
        del os.environ["PF_TEST_SECRET"]
    args, names, text = json.loads(seen.read_text())
    assert args == ["-x", f"$(touch {tmp_path}/shell)", ";", "true"]
    assert not (tmp_path / "shell").exists()
    assert "PF_TEST_SECRET" not in names
    assert text.startswith(out) and "\x1b[32m+x\x1b[0m" in text
    assert out.startswith("session abc123") and "diff --git" not in out and err == ""


def test_no_pager_for_stat_or_without_one(session: Session, tmp_path: Path) -> None:
    # Covers: FR-REV-006
    (session.ws / "a.txt").write_text("one\nx\n")
    pager = _fake_pager(tmp_path, f"open({str(tmp_path / 'ran')!r}, 'w')")
    out, _ = _on_terminal(session, f"'{pager}'", stat=True)
    assert "diff --git" not in out and not (tmp_path / "ran").exists()
    assert "diff --git" in _on_terminal(session, "")[0]
    for broken in ("no-such-pager-here", "'unclosed", "./relative"):
        out, err = _on_terminal(session, broken)
        assert "diff --git" in out
        assert err == "warning: the pager named in PAGER could not be started\n"


def test_no_color_is_respected(
    session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (session.ws / "a.txt").write_text("one\nx\n")
    monkeypatch.setenv("NO_COLOR", "1")
    assert ESC not in _on_terminal(session, "")[0]


def test_ctrl_c_belongs_to_the_pager(tmp_path: Path) -> None:
    pager = _fake_pager(
        tmp_path,
        "import os, signal, sys\nsys.stdin.read(1)\nos.kill(os.getppid(), signal.SIGINT)\n"
        f"open({str(tmp_path / 'done')!r}, 'w')",
    )
    before = signal.getsignal(signal.SIGINT)
    page([str(pager)], b"x" * 1_000_000)  # it quits without reading everything
    assert (tmp_path / "done").exists()
    assert signal.getsignal(signal.SIGINT) is before


def test_sigterm_ends_the_pager_too(tmp_path: Path) -> None:
    # Covers: NFR-REL-005
    pid_file = tmp_path / "pid"
    pager = _fake_pager(
        tmp_path,
        f"import os, signal, time\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
        "os.kill(os.getppid(), signal.SIGTERM)\ntime.sleep(60)",
    )
    with SignalGuard() as guard, pytest.raises(Interrupted), guard.armed():
        page([str(pager)], b"x")
    assert not Path(f"/proc/{pid_file.read_text()}").exists()


# --- Which session --------------------------------------------------------------------------------


def test_the_newest_ended_session_is_the_default(
    session: Session, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    for session_id, created, state in (
        ("abd999", "2026-12-16T09:03:00Z", State.ENDED),
        ("zzzzzz", "2026-12-17T09:03:00Z", State.RUNNING),
    ):
        Session(session.root, os.environ, session_id=session_id).record(state, created)
    assert _review(capsys)[1].startswith("session abd999 ")
    os.chdir(tmp_path)  # an explicit ID works anywhere
    assert _review(capsys, "abc")[1].startswith("session abc123 ")
    assert _review(capsys)[0] == ExitCode.PROJECT

    code, out, err = _review(capsys, "ab")
    assert (code, out) == (ExitCode.PROJECT, "") and "'ab' matches 2 sessions" in err
    for unknown in ("q", "abc1234", "../abc", "ABC", ""):
        assert _review(capsys, unknown)[0] == ExitCode.PROJECT


def test_no_ended_session(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    shutil.rmtree(session.dir)
    code, _, err = _review(capsys)
    assert code == ExitCode.PROJECT and "no ended session for this project" in err


@pytest.mark.parametrize(
    ("state", "code"),
    [
        (State.RUNNING, ExitCode.REFUSED),
        (State.READY, ExitCode.REFUSED),
        (State.CREATING, ExitCode.REFUSED),
        (State.FAILED, ExitCode.PROJECT),
        (State.APPLYING, ExitCode.OK),
    ],
)
def test_the_state_decides(
    session: Session, capsys: pytest.CaptureFixture[str], state: State, code: ExitCode
) -> None:
    session.record(state)
    assert _review(capsys, session.id)[0] == code


def test_a_damaged_record(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    (session.dir / records.RECORD).write_text("{}")
    assert _review(capsys, session.id)[0] == ExitCode.PROJECT


# --- It only reads, and it is logged --------------------------------------------------------------


def test_review_logs_counts_and_changes_nothing_else(
    session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-REV-003, FR-AUD-001
    (session.ws / ".envrc").write_text("x\ny\n")
    (session.ws / "logo.bin").write_bytes(b"\0")
    before = sorted(os.listdir(session.dir)), (session.dir / records.RECORD).read_bytes()
    _review(capsys)
    assert before == (sorted(os.listdir(session.dir)), (session.dir / records.RECORD).read_bytes())
    line = json.loads(log_path(session.id, os.environ).read_text())
    assert line.pop("ts")
    assert line == {
        "session": "abc123",
        "event": "changes.summary",
        **dict(added=1, changed=1, deleted=0, renamed=0, binary=1, host_code=1, refused=0),
        **dict(lines_added=2, lines_deleted=0),
    }


def test_review_works_without_a_log(session: Session, capsys: pytest.CaptureFixture[str]) -> None:
    path = log_path(session.id, os.environ)
    path.mkdir(parents=True)
    code, out, err = _review(capsys)
    assert code == ExitCode.OK and "no changes" in out
    assert err == "warning: the review could not be written to the audit log\n"


def test_a_missing_pager_program_is_an_error_for_the_caller() -> None:
    with pytest.raises(ProjectFenceError, match="pager was not found"):
        page(["no-such-pager-here"], b"")
