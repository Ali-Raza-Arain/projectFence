"""``run`` end to end without a container (T4.5): a real sample repository, the real copy,
baseline, records, lock and gateway; the sandbox and the environment checks are faked."""

import errno
import json
import os
import signal
import socket
import threading
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from projectfence import audit as audit_mod
from projectfence.changes import Refused, read_session_policy
from projectfence.cli import main, run_command
from projectfence.cli.run_command import end_lines
from projectfence.envcheck import Check, Status
from projectfence.errors import Category, Interrupted, ProjectFenceError
from projectfence.policy import Policy
from projectfence.sandbox import pin, podman
from projectfence.sessions import lock, records, recovery
from projectfence.sessions import run as run_mod
from projectfence.sessions.network import Blocked
from projectfence.sessions.records import State
from projectfence.sessions.run import Declined, Ended, run_session
from projectfence.system.git import git
from projectfence.system.tracker import TRACKER, Tracker
from support.repos import commit, new_repo

FAKE_KEY = "sk-ant-FAKE-TEST-KEY-0000"


@dataclass
class FakeUi:
    approve_answer: bool = True
    lines: list[str] = field(default_factory=list)
    failed: list[Check] = field(default_factory=list)
    restored: int = 0

    def checks_failed(self, rows: Sequence[Check]) -> None:
        self.failed.extend(rows)

    def approve(self, root: Path, policy: Policy) -> bool:
        return self.approve_answer

    def line(self, text: str) -> None:
        self.lines.append(text)

    def restore_terminal(self) -> None:
        self.restored += 1


@dataclass
class FakeSandbox:
    environ: dict[str, str]
    code: int = 3
    wait_error: BaseException | None = None
    open_error: BaseException | None = None
    attach_error: BaseException | None = None
    specs: list[podman.Spec] = field(default_factory=list)
    states_at_open: list[State] = field(default_factory=list)
    states_with_agent: list[State] = field(default_factory=list)
    stopped: int = 0

    def open(self, spec: podman.Spec, environ: Any, *, tracker: Any, before_attach: Any) -> Any:
        self.specs.append(spec)
        self.states_at_open.append(records.read(self.environ, spec.session_id).state)
        if self.open_error is not None:
            raise self.open_error
        before_attach()
        self.states_with_agent.append(records.read(self.environ, spec.session_id).state)
        if self.attach_error is not None:
            raise self.attach_error
        work = spec.workspace
        (work / "a.txt").write_text("changed by the agent\n")  # one change
        (work / "new.txt").write_text("new\n")  # one addition
        return object()

    def wait(self, sandbox: Any) -> int:
        if self.wait_error is not None:
            raise self.wait_error
        return self.code

    def stop(self, sandbox: Any) -> None:
        self.stopped += 1


@pytest.fixture
def project(tmp_path: Path) -> Path:
    repo = new_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("a\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("guide\n")
    (repo / ".env").write_text("FAKE_SECRET=obviously-fake\n")
    git(["add", "a.txt", "docs"], cwd=repo)
    commit(repo, "first")
    return repo


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    return {
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "XDG_RUNTIME_DIR": str(runtime),
        "TERM": "xterm-256color",
    }


@pytest.fixture
def fake(
    environ: dict[str, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[FakeSandbox]:
    binary = tmp_path / "claude-2.1.319"
    binary.write_bytes(b"\x7fELF fake")
    monkeypatch.setattr(run_mod, "machine_checks", lambda env: [])
    monkeypatch.setattr(run_mod, "prerequisites", lambda env, image, binary: [])
    monkeypatch.setattr(pin, "current_binary", lambda env: binary)
    monkeypatch.setattr(pin, "current", lambda env: "2.1.319")
    sandbox = FakeSandbox(environ)
    monkeypatch.setattr(podman, "wait", sandbox.wait)
    monkeypatch.setattr(podman, "stop", sandbox.stop)
    yield sandbox
    TRACKER.teardown()


def start(
    project: Path, environ: dict[str, str], fake: FakeSandbox, ui: FakeUi, **kw: Any
) -> Ended:
    return run_session(project, environ, ui, open_sandbox=fake.open, **kw)


def events(environ: dict[str, str], session_id: str) -> list[dict[str, Any]]:
    path = Path(environ["XDG_STATE_HOME"]) / "projectfence" / "logs" / f"{session_id}.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_a_session_end_to_end(project: Path, environ: dict[str, str], fake: FakeSandbox) -> None:
    # Covers: FR-SES-001, FR-SES-002, FR-SES-005, FR-SES-008, FR-SBX-011, NFR-USE-002
    ui = FakeUi()
    ended = start(project, environ, fake, ui)
    sid = ended.session_id
    gateway_dir = Path(environ["XDG_RUNTIME_DIR"]) / "projectfence" / sid
    assert not gateway_dir.exists()  # stopped by the session itself, before the last teardown
    assert TRACKER.teardown() == []
    assert ended.changed_files == 2 and ended.claude_code == 3
    workspace = records.sessions_folder(environ) / sid / "workspace"
    record = records.read(environ, sid)
    assert record.state is State.ENDED and record.changed_files == 2 and not ended.empty
    assert record.claude_version == "2.1.319"
    saved = read_session_policy(workspace.parent)  # for review and apply (T5.1)
    assert saved.refuses(".env") is Refused.EXCLUDED and saved.refuses("a.txt") is None
    assert fake.states_at_open == [State.READY]
    assert fake.states_with_agent == [State.RUNNING]  # written before the agent starts
    assert fake.stopped == 1
    assert (workspace / "new.txt").exists()  # kept after teardown (N1)
    assert not (workspace / ".env").exists()  # excluded by the default policy
    assert ui.lines[0] == (
        f"session {sid} · project {project} · runtime podman · image {podman.DEFAULT_IMAGE}"
    )
    assert ui.lines[1] == (
        "Claude Code 2.1.319 · excluded 1 file · read-only 0 paths"
        " · allowed domains: Anthropic only"
    )
    names = [event["event"] for event in events(environ, sid)]
    assert names[:2] == ["session.created", "policy.loaded"]
    assert names.index("copy.done") < names.index("sandbox.started") < names.index("sandbox.ended")
    spec = fake.specs[0]
    assert spec.credentials is not None and spec.api_key is None
    assert spec.claude_config.parent.name == "claude"
    lock.acquire(environ, spec.claude_config.name, tracker=Tracker()).release()  # lock released


def test_end_lines(tmp_path: Path) -> None:
    # Covers: FR-SES-008, FR-NET-007
    blocked = Blocked(total=1, top=(("registry.npmjs.org", 1),), more=0)
    ended = Ended("k3f9qa", 7, blocked, 0, tmp_path / "k3f9qa.jsonl")
    assert end_lines(ended) == [
        "session k3f9qa ended · 7 files changed · 1 network attempt blocked",
        "blocked: registry.npmjs.org (1)",
        f"log: {tmp_path / 'k3f9qa.jsonl'}",
        "next: projectfence review k3f9qa",
        "      projectfence apply k3f9qa",
        "      projectfence discard k3f9qa",
    ]
    none = Blocked(total=0, top=(), more=0)
    other = Ended("k3f9qa", 1, none, 3, tmp_path / "l")
    assert end_lines(other)[0] == (
        "session k3f9qa ended · 1 file changed · 0 network attempts blocked · Claude Code exit 3"
    )
    empty = Ended("k3f9qa", 0, none, 0, tmp_path / "l", empty=True)
    assert end_lines(empty)[2:] == ["next: projectfence discard k3f9qa"]


def test_sandbox_failure_leaves_no_session(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: NFR-SEC-003, FR-NET-008 (part)
    fake.open_error = ProjectFenceError("no sandbox", "fix", Category.SANDBOX)
    with pytest.raises(ProjectFenceError):
        start(project, environ, fake, FakeUi())
    (sid,) = records.session_ids(environ)
    assert records.read(environ, sid).state is State.FAILED
    assert TRACKER.teardown() == []
    assert records.session_ids(environ) == []


def test_read_only_files_reach_the_sandbox(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: FR-SBX-007, TH-07 (part)
    (project / ".projectfence.yaml").write_text('version: 1\nread_only:\n  - "docs/"\n')
    start(project, environ, fake, FakeUi())
    assert fake.specs[0].read_only == ("docs/guide.md",)


def test_a_replacement_reaches_the_sandbox_read_only(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: FR-WS-012, FR-SBX-007 (part), FR-AUD-001 (part), TH-02 (part)
    (project / "sample").write_text("FAKE=dummy\n")
    git(["add", "sample"], cwd=project)
    (project / ".projectfence.yaml").write_text("version: 1\nreplace:\n  .env: sample\n")
    ui = FakeUi()
    ended = start(project, environ, fake, ui)
    assert fake.specs[0].read_only == (".env",)
    workspace = records.sessions_folder(environ) / ended.session_id / "workspace"
    assert (workspace / ".env").read_text() == "FAKE=dummy\n"
    assert ended.changed_files == 2  # the fake agent's own two; the replacement is none
    assert " · excluded 1 file · replaced 1 file · read-only 0 paths · " in ui.lines[1]
    logged = events(environ, ended.session_id)
    assert next(e for e in logged if e["event"] == "policy.loaded")["replaced"] == 1
    assert "obviously-fake" not in json.dumps(logged) and "dummy" not in json.dumps(logged)


def test_a_bad_stand_in_stops_the_session_before_anything_is_created(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: FR-POL-005, FR-WS-012, TH-23 (part)
    (project / ".projectfence.yaml").write_text("version: 1\nreplace:\n  b.key: .env\n")
    with pytest.raises(ProjectFenceError, match="git does not track it") as caught:
        start(project, environ, fake, FakeUi())
    assert caught.value.category is Category.POLICY
    assert fake.specs == [] and records.session_ids(environ) == []


END = 'version: 1\nnetwork: {on_block: "end"}\n'


def _attempt(environ: dict[str, str], session_id: str, target: str) -> None:
    """What the agent's request looks like to the session's real gateway."""
    path = Path(environ["XDG_RUNTIME_DIR"]) / "projectfence" / session_id / "gw.sock"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect(str(path))
        sock.sendall(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
        assert sock.recv(100).startswith(b"HTTP/1.1 403")


@pytest.mark.parametrize("exits_by_itself", [False, True])
def test_a_blocked_attempt_ends_the_session(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    exits_by_itself: bool,
) -> None:
    # Covers: FR-NET-009, FR-SES-003 (part), FR-SES-005, FR-AUD-001 (part), TH-09 (part)
    (project / ".projectfence.yaml").write_text(END)

    def wait_or_end(sandbox: object, ending: threading.Event) -> int:
        _attempt(environ, fake.specs[0].session_id, "evil.example:443")
        if exits_by_itself:  # before ProjectFence could look
            return 0
        assert ending.wait(5)
        return -1

    monkeypatch.setattr(podman, "wait_or_end", wait_or_end)
    ui = FakeUi()
    ended = start(project, environ, fake, ui)
    assert ended.forbidden == ("evil.example", 443)
    assert ui.restored == (0 if exits_by_itself else 1)  # a killed agent leaves its modes on
    assert "a blocked network attempt ends this session (network.on_block)" in ui.lines
    assert fake.stopped == 1 and ended.changed_files == 2
    workspace = records.sessions_folder(environ) / ended.session_id / "workspace"
    assert (workspace / "new.txt").exists()  # the work is kept
    assert records.read(environ, ended.session_id).state is State.ENDED
    logged = events(environ, ended.session_id)
    names = [event["event"] for event in logged]
    assert names.index("net.block") < names.index("sandbox.ended")
    assert next(e for e in logged if e["event"] == "sandbox.ended")["how"] == "blocked"
    assert "Claude Code exit" not in end_lines(ended)[0]


@pytest.mark.parametrize("target", ["mcp-proxy.anthropic.com:443", ""])
def test_with_the_option_other_sessions_end_as_usual(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    # Covers: FR-NET-009, FR-NET-007 (part)
    (project / ".projectfence.yaml").write_text(END)

    def wait_or_end(sandbox: object, ending: threading.Event) -> int:
        if target:
            _attempt(environ, fake.specs[0].session_id, target)
        return 3

    monkeypatch.setattr(podman, "wait_or_end", wait_or_end)
    ended = start(project, environ, fake, FakeUi())
    assert ended.forbidden is None and ended.claude_code == 3
    assert ended.blocked.total == (1 if target else 0)
    logged = events(environ, ended.session_id)
    assert next(e for e in logged if e["event"] == "sandbox.ended")["how"] == "exit"


def test_without_the_option_a_blocked_attempt_ends_nothing(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-NET-006
    def wait(sandbox: object) -> int:
        _attempt(environ, fake.specs[0].session_id, "evil.example:443")
        return 0

    monkeypatch.setattr(podman, "wait", wait)
    ui = FakeUi()
    ended = start(project, environ, fake, ui)
    assert ended.forbidden is None and ended.blocked.total == 1
    assert not any("on_block" in line for line in ui.lines)


def test_a_signal_wins_over_a_blocked_attempt(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-NET-009 (part), FR-SES-003 (part)
    (project / ".projectfence.yaml").write_text(END)

    def wait_or_end(sandbox: object, ending: threading.Event) -> int:
        _attempt(environ, fake.specs[0].session_id, "evil.example:443")
        raise Interrupted(signal.SIGTERM)

    monkeypatch.setattr(podman, "wait_or_end", wait_or_end)
    ui = FakeUi()
    with pytest.raises(Interrupted):
        start(project, environ, fake, ui)
    (sid,) = records.session_ids(environ)
    assert ui.restored == 1
    assert fake.stopped == 1 and records.read(environ, sid).state is State.ENDED
    assert next(e for e in events(environ, sid) if e["event"] == "sandbox.ended")["how"] == "signal"


@pytest.mark.parametrize(
    ("forbidden", "named"),
    [
        (("evil.example", 443), "evil.example:443"),
        (("", 0), "(bad request)"),
        (("a\x1b[2Jb", 1), "a\\x1b[2Jb:1"),  # escaped, and only once
    ],
)
def test_run_exits_7_and_names_the_host(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    forbidden: tuple[str, int],
    named: str,
) -> None:
    # Covers: FR-NET-009, FR-SES-008 (part)
    blocked = Blocked(total=1, top=((forbidden[0], 1),), more=0)
    ended = Ended("k3f9qa", 1, blocked, -1, tmp_path / "l", forbidden=forbidden)
    monkeypatch.setattr(run_command, "run_session", lambda *a, **k: ended)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert main(["run"]) == 7
    err = capsys.readouterr().err
    assert "projectfence review k3f9qa" in err
    assert f"error: the session was ended because of a blocked network attempt: {named}\n" in err
    assert err.index("next:") < err.index("error:")


def test_names_on_the_terminal_are_escaped(
    project: Path, environ: dict[str, str], fake: FakeSandbox, tmp_path: Path
) -> None:
    # Covers: FR-REV-007 (part), TH-12 (part)
    esc = chr(27)
    hostile = project.rename(tmp_path / f"repo{esc}[2J")
    (hostile / f"out{esc}[2J").symlink_to("/etc/hostname")
    ui = FakeUi()
    ended = start(hostile, environ, fake, ui)
    assert any(line.startswith("warning: symlink out") for line in ui.lines)
    folder = tmp_path / f"w{esc}[2J"
    lines = [*ui.lines, *end_lines(replace(ended, log=folder))]
    assert not any(esc in line for line in lines)


def test_a_start_failure_shows_podmans_last_lines(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-USE-001 (part)
    def fail(*args: Any, **kwargs: Any) -> Ended:
        raise podman.StartFailed("the sandbox could not be started", "first\nsecond")

    monkeypatch.setattr(run_command, "run_session", fail)
    assert main(["run"]) == 6
    err = capsys.readouterr().err
    assert err.startswith("  | first\n  | second\nerror: the sandbox could not be started\n")


def test_failed_checks_start_nothing(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-ENV-005, NFR-SEC-003
    row = Check(Status.FAIL, "podman", "not found", "install podman")
    monkeypatch.setattr(run_mod, "prerequisites", lambda env, image, binary: [row])
    ui = FakeUi()
    with pytest.raises(ProjectFenceError) as caught:
        start(project, environ, fake, ui)
    assert caught.value.exit_code == 5 and ui.failed == [row]
    assert records.session_ids(environ) == [] and fake.specs == []


def test_declined_policy_starts_nothing(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: FR-POL-011 (part)
    with pytest.raises(Declined):
        start(project, environ, fake, FakeUi(approve_answer=False))
    assert records.session_ids(environ) == [] and fake.specs == []


def test_second_session_in_the_project_is_refused(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: FR-SES-007
    from projectfence.policy.approval import project_id

    held = lock.acquire(environ, project_id(project), tracker=Tracker())
    try:
        with pytest.raises(ProjectFenceError) as caught:
            start(project, environ, fake, FakeUi())
        assert caught.value.exit_code == 7
    finally:
        held.release()
    assert records.session_ids(environ) == []


def test_api_key_env(project: Path, environ: dict[str, str], fake: FakeSandbox) -> None:
    # Covers: FR-AUTH-002
    with pytest.raises(ProjectFenceError) as caught:
        start(project, environ, fake, FakeUi(), api_key_env=True)
    assert caught.value.exit_code == 5
    TRACKER.teardown()
    start(project, {**environ, "ANTHROPIC_API_KEY": FAKE_KEY}, fake, FakeUi(), api_key_env=True)
    assert fake.specs[-1].api_key == FAKE_KEY and fake.specs[-1].credentials is None


def test_signal_during_the_session_still_ends_it(
    project: Path, environ: dict[str, str], fake: FakeSandbox
) -> None:
    # Covers: FR-SES-003, FR-SES-005
    fake.wait_error = Interrupted(signal.SIGTERM)
    with pytest.raises(Interrupted):
        start(project, environ, fake, FakeUi())
    assert TRACKER.teardown() == []
    (sid,) = records.session_ids(environ)
    assert records.read(environ, sid).state is State.ENDED
    assert fake.stopped == 1
    assert next(e for e in events(environ, sid) if e["event"] == "sandbox.ended")["how"] == "signal"
    assert (records.sessions_folder(environ) / sid / "workspace" / "a.txt").exists()


def test_a_signal_during_the_count_still_ends_the_session(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SES-003, FR-SES-005
    def interrupted(*_: Any) -> None:
        raise Interrupted(signal.SIGINT)

    monkeypatch.setattr(run_mod, "change_set", interrupted)
    ended = start(project, environ, fake, FakeUi())
    record = records.read(environ, ended.session_id)
    assert record.state is State.ENDED and record.changed_files == -1
    assert end_lines(ended)[0].startswith(f"session {ended.session_id} ended")


# --- how a session ends, in its audit log (T6.1) ----------------------------------------------

HIDDEN = "obviously-fake message text"


def run_cli(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> int:
    """``projectfence run`` through ``main``, with the fake sandbox."""
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(project)
    monkeypatch.setattr(run_command, "run_session", partial(run_session, open_sandbox=fake.open))
    monkeypatch.setattr(run_command.TerminalUi, "approve", lambda self, root, policy: True)
    return main(["run"])


def only_log(environ: dict[str, str]) -> list[dict[str, Any]]:
    (path,) = (Path(environ["XDG_STATE_HOME"]) / "projectfence" / "logs").iterdir()
    assert HIDDEN not in path.read_text()  # never the message of an exception
    return events(environ, path.stem)


def fill_the_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    def full(fd: int, data: bytes) -> None:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(audit_mod, "write_all", full)


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (ProjectFenceError(HIDDEN, "fix", Category.SANDBOX), 6),
        (Interrupted(signal.SIGTERM), 143),
        (RuntimeError(HIDDEN), 1),
    ],
)
def test_a_failed_start_is_logged_with_its_exit_code(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    error: BaseException,
    code: int,
) -> None:
    # Covers: FR-AUD-001, FR-AUD-003
    fake.open_error = error
    assert run_cli(project, environ, fake, monkeypatch) == code
    log = only_log(environ)
    names = [event["event"] for event in log]
    assert next(e for e in log if e["event"] == "session.failed")["exit_code"] == code
    assert "sandbox.ended" not in names
    assert ("internal.error" in names) is (code == 1)
    assert records.session_ids(environ) == []  # cleaned up as before; only the log is left


@pytest.mark.parametrize("where", ["wait_error", "attach_error"])
@pytest.mark.parametrize(
    ("error", "how", "code"),
    [(RuntimeError(HIDDEN), "error", 1), (Interrupted(signal.SIGHUP), "signal", 129)],
)
def test_an_error_is_not_logged_as_a_signal(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    error: BaseException,
    how: str,
    code: int,
) -> None:
    # Covers: FR-AUD-001, FR-AUD-003
    setattr(fake, where, error)
    restored: list[object] = []
    monkeypatch.setattr(run_command.SavedTerminal, "restore", lambda self: restored.append(self))
    assert run_cli(project, environ, fake, monkeypatch) == code
    assert len(restored) == 1  # Claude Code may have left its modes on (D70)
    log = only_log(environ)
    (ended,) = [event for event in log if event["event"] == "sandbox.ended"]
    assert (ended["how"], ended["code"]) == (how, -1)
    assert "session.failed" not in [event["event"] for event in log]
    bugs = [event for event in log if event["event"] == "internal.error"]
    assert len(bugs) == (1 if how == "error" else 0)
    if bugs:
        assert bugs[0]["error_type"] == "builtins.RuntimeError"
        assert any("in run_session" in place for place in bugs[0]["locations"])


def test_what_run_cannot_remove_is_logged(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-AUD-001, NFR-REL-001 (part)
    def undo() -> None:
        raise PermissionError(HIDDEN)

    TRACKER.register("sandbox projectfence-x1", undo)  # torn down after the log is closed
    assert run_cli(project, environ, fake, monkeypatch) == 8
    (left,) = [event for event in only_log(environ) if event["event"] == "cleanup.failed"]
    assert (left["resource"], left["error"]) == ("sandbox projectfence-x1", "PermissionError")


def test_a_full_disk_at_the_end_changes_nothing_but_a_warning(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: FR-SES-003, FR-SES-005, FR-AUD-001 (part)
    def wait(sandbox: Any) -> int:
        fill_the_disk(monkeypatch)
        return 0

    monkeypatch.setattr(podman, "wait", wait)
    assert run_cli(project, environ, fake, monkeypatch) == 0
    (sid,) = records.session_ids(environ)
    assert records.read(environ, sid).state is State.ENDED and fake.stopped == 1
    err = capsys.readouterr().err
    assert "warning: the end of the session could not be written to the audit log" in err


def test_a_full_disk_does_not_hide_why_the_start_failed(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-003, FR-AUD-001 (part)
    def fail(*args: Any, **kwargs: Any) -> Any:
        fill_the_disk(monkeypatch)
        raise ProjectFenceError("no sandbox", "fix", Category.SANDBOX)

    monkeypatch.setattr(fake, "open", fail)
    assert run_cli(project, environ, fake, monkeypatch) == 6
    assert records.session_ids(environ) == []


@pytest.mark.parametrize("command", ["review", "apply", "discard"])
def test_a_bug_in_a_later_command_is_in_the_sessions_log(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
) -> None:
    # Covers: FR-AUD-001, FR-AUD-003
    assert run_cli(project, environ, fake, monkeypatch) == 0
    before = only_log(environ)

    def bug(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError(HIDDEN)

    monkeypatch.setattr(f"projectfence.cli.{command}_command.change_set", bug)
    assert main([command]) == 1
    log = only_log(environ)
    assert log[: len(before)] == before
    assert [event["event"] for event in log[len(before) :]] == ["internal.error"]
    assert TRACKER.session is None  # the next command starts without a session


def test_a_warning_is_logged(project: Path, environ: dict[str, str], fake: FakeSandbox) -> None:
    # Covers: FR-AUD-001
    (project / "out").symlink_to("/etc/hostname")
    ended = start(project, environ, fake, FakeUi())
    found = [e for e in events(environ, ended.session_id) if e["event"] == "warning"]
    assert [e["kind"] for e in found if e["path"] == "out"] == ["outside-link"], found


def test_a_log_that_misses_only_the_first_line_of_the_end_is_named(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: FR-AUD-001 (part)
    real = audit_mod.write_all

    def full_for_the_end(fd: int, data: bytes) -> None:
        if b"sandbox.ended" in data:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        real(fd, data)

    monkeypatch.setattr(audit_mod, "write_all", full_for_the_end)
    assert run_cli(project, environ, fake, monkeypatch) == 0
    assert "could not be written to the audit log" in capsys.readouterr().err
    assert only_log(environ)[-1]["event"] == "changes.summary"


def fail_record(monkeypatch: pytest.MonkeyPatch, state: State) -> None:
    """The disk is full when the record gets to ``state``. The error names a file."""
    real = records.write

    def write(environ: Any, record: records.Record) -> None:
        if record.state is state:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), HIDDEN)
        real(environ, record)

    monkeypatch.setattr(records, "write", write)


def test_an_end_that_cannot_be_saved_is_a_warning_and_is_finished_later(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: FR-SES-003, FR-SES-004, FR-SES-005
    with monkeypatch.context() as patched:
        fail_record(patched, State.ENDED)
        assert run_cli(project, environ, fake, patched) == 0
    err = capsys.readouterr().err
    assert (
        "warning: the end of the session could not be saved (No space left on device); "
        "free some space, and the next command finishes it\n"
    ) in err
    assert HIDDEN not in err and "error:" not in err and "2 files changed" in err
    (sid,) = records.session_ids(environ)
    assert records.read(environ, sid).state is State.RUNNING and fake.stopped == 1
    assert only_log(environ)[-1]["event"] == "changes.summary"

    monkeypatch.setattr(records, "owner_alive", lambda owner: False)  # that command has ended
    recovery.recover(environ, remove=lambda session_id, env: None)
    assert records.read(environ, sid).state is State.ENDED
    assert (records.sessions_folder(environ) / sid / "workspace" / "new.txt").exists()


@pytest.mark.parametrize("state", [State.CREATING, State.READY, State.RUNNING])
def test_a_full_disk_during_the_setup_is_not_called_a_bug(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    state: State,
) -> None:
    # Covers: NFR-SEC-003, NFR-USE-001, FR-AUD-001 (part)
    fail_record(monkeypatch, state)
    assert run_cli(project, environ, fake, monkeypatch) == 5
    assert capsys.readouterr().err.endswith(
        "error: the session could not be set up: No space left on device\n"
        "  fix: free some disk space or check the permissions, then run again\n"
    )
    assert fake.states_with_agent == []  # the agent never started
    assert records.session_ids(environ) == []  # so nothing of the session is kept
    if state is not State.CREATING:  # before that, there is no log
        log = only_log(environ)
        assert (log[-1]["event"], log[-1]["exit_code"]) == ("session.failed", 5)


def test_a_log_that_cannot_be_created_stops_the_start(
    project: Path, environ: dict[str, str], fake: FakeSandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-003, FR-AUD-001 (part)
    (Path(environ["XDG_STATE_HOME"]) / "projectfence").mkdir(parents=True)
    (Path(environ["XDG_STATE_HOME"]) / "projectfence" / "logs").write_text("in the way")
    assert run_cli(project, environ, fake, monkeypatch) == 5
    assert fake.specs == [] and records.session_ids(environ) == []


def test_a_bug_is_still_reported_if_the_log_cannot_be_opened_again(
    project: Path,
    environ: dict[str, str],
    fake: FakeSandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: FR-AUD-001 (part)
    class Unopenable:
        @staticmethod
        def open(session: str, environ: Any) -> Any:
            raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr("projectfence.cli.AuditLog", Unopenable)
    fake.open_error = RuntimeError(HIDDEN)
    assert run_cli(project, environ, fake, monkeypatch) == 1
    assert "the details were saved to" in capsys.readouterr().err
