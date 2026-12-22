"""``run`` end to end without a container (T4.5): a real sample repository, the real copy,
baseline, records, lock and gateway; the sandbox and the environment checks are faked."""

import json
import signal
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from projectfence.changes import Refused, read_session_policy
from projectfence.cli import main, run_command
from projectfence.cli.run_command import end_lines
from projectfence.envcheck import Check, Status
from projectfence.errors import Category, Interrupted, ProjectFenceError
from projectfence.policy import Policy
from projectfence.sandbox import pin, podman
from projectfence.sessions import lock, records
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

    def checks_failed(self, rows: Sequence[Check]) -> None:
        self.failed.extend(rows)

    def approve(self, root: Path, policy: Policy) -> bool:
        return self.approve_answer

    def line(self, text: str) -> None:
        self.lines.append(text)


@dataclass
class FakeSandbox:
    environ: dict[str, str]
    code: int = 3
    wait_error: BaseException | None = None
    open_error: BaseException | None = None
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
