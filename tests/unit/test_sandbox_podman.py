"""Unit tests for the Podman runtime with a fake runner (T4.1): the argument lists, the start
order, the environment, the mounts, teardown and leftovers. No container is started here."""

import csv
import json
import os
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from projectfence.errors import Category, ProjectFenceError
from projectfence.policy.loader import Limits
from projectfence.sandbox import podman
from projectfence.system.run import Result
from projectfence.system.tracker import Tracker

SID = "k3f9qa"
FAKE_KEY = "sk-ant-FAKE-TEST-KEY-0000"


@dataclass
class Call:
    args: tuple[str, ...]
    env: Mapping[str, str]
    cwd: Any
    pending: list[str]


@dataclass
class FakePodman:
    tracker: Tracker
    fail: str = ""  # the podman subcommand that fails
    ready: bool = True
    missing_images: tuple[str, ...] = ()
    ps_output: bytes = b"[]"
    wait_output: bytes = b"137\n"
    calls: list[Call] = field(default_factory=list)
    attached: list[Call] = field(default_factory=list)

    def run(
        self, args: Sequence[str], *, timeout: float, env: Any = None, cwd: Any = None, **_: Any
    ) -> Result:
        assert timeout > 0
        call = Call(tuple(args), dict(env or {}), cwd, self.tracker.pending())
        self.calls.append(call)
        sub = args[1]
        out = b""
        code = 0
        if sub == self.fail:
            code = 125
        elif sub == "image":
            code = 1 if args[3] in self.missing_images else 0
        elif sub == "logs":
            out = b"relay: ready\n" if self.ready else b""
        elif sub == "ps":
            out = self.ps_output
        elif sub == "wait":
            out = self.wait_output
        return Result(tuple(args), code, out, b"")

    def run_attached(self, args: Sequence[str], *, env: Any = None, cwd: Any = None) -> Any:
        self.attached.append(Call(tuple(args), dict(env or {}), cwd, self.tracker.pending()))
        return FakeAttached()

    def subs(self) -> list[str]:
        return [
            " ".join(call.args[1:4]) if call.args[1] == "image" else call.args[1]
            for call in self.calls
        ]


class FakeAttached:
    killed = 0
    exited = True
    asked: list[float]

    def __init__(self) -> None:
        self.asked = []

    def ended(self, timeout: float = 0) -> bool:
        self.asked.append(timeout)
        return self.exited

    def wait(self) -> int:
        return 7

    def kill(self, timeout: float = 10) -> None:
        self.killed += 1


@pytest.fixture
def session(tmp_path: Path) -> Path:
    root = tmp_path / "sessions" / SID
    (root / "workspace" / "docs").mkdir(parents=True)
    (root / "workspace" / "docs" / "spec.md").write_text("x")
    for name in ("claude", "gw"):
        (tmp_path / name).mkdir()
    (tmp_path / "claude-bin").write_bytes(b"#!fake")
    (tmp_path / "claude-bin").chmod(0o755)
    (tmp_path / "creds.json").write_text("{}")
    return root


def make_spec(session: Path, **changes: Any) -> podman.Spec:
    base = session.parent.parent
    spec = podman.Spec(
        session_id=SID,
        session_dir=session,
        read_only=("docs/spec.md",),
        claude_config=base / "claude",
        credentials=base / "creds.json",
        claude_binary=base / "claude-bin",
        gateway_dir=base / "gw",
        limits=Limits(memory_mib=2048, cpus=1.5, pids=300),
        image=None,
        term="xterm-256color",
    )
    return replace(spec, **changes)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakePodman:
    fake = FakePodman(Tracker())
    monkeypatch.setattr(podman, "run", fake.run)
    monkeypatch.setattr(podman, "run_attached", fake.run_attached)
    monkeypatch.setattr(podman.time, "sleep", lambda _: None)  # type: ignore[attr-defined]
    return fake


def mounts(args: Sequence[str]) -> list[dict[str, str]]:
    """Parse every ``--mount`` back with a CSV reader, as Podman does."""
    found = []
    for arg in args:
        if arg.startswith("--mount="):
            row = next(csv.reader([arg.removeprefix("--mount=")]))
            found.append(dict(item.split("=", 1) for item in row))
    return found


# --- the agent's container -------------------------------------------------------------------


def test_create_args_hardening_network_and_limits(session: Path) -> None:
    # Covers: FR-SBX-003, FR-SBX-004, FR-SBX-005, FR-SBX-006, FR-SBX-014, TH-17 (part), TH-18 (part)
    args, _ = podman.create_args(make_spec(session))
    for flag in (
        f"--network=container:projectfence-{SID}-relay",  # the relay owns it (T4.5 decision 7)
        f"--userns=container:projectfence-{SID}-relay",
        f"--user={os.getuid()}:{os.getgid()}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--tmpfs=/tmp",
        "--tmpfs=/sys:ro,size=0",  # no host interfaces (T4.5 decision 8)
        "--pull=never",
        "--http-proxy=false",
        "--memory=2048m",
        "--memory-swap=2048m",
        "--cpus=1.5",
        "--pids-limit=300",
        f"--name=projectfence-{SID}",
        f"--label=projectfence.session={SID}",
        "--workdir=/workspace",
    ):
        assert flag in args, flag
    assert args[0] == "create"
    assert args[-2:] == [podman.DEFAULT_IMAGE, podman.BINARY]
    assert not any(arg.startswith("--privileged") or "--cap-add" in arg for arg in args)


def test_create_uses_the_policy_image(session: Path) -> None:
    # Covers: FR-SBX-014
    args, _ = podman.create_args(make_spec(session, image="docker.io/library/ubuntu:24.04"))
    assert args[-2] == "docker.io/library/ubuntu:24.04"


def test_environment_is_only_the_listed_variables(session: Path) -> None:
    # Covers: FR-SBX-008, FR-SBX-012
    args, secret = podman.create_args(make_spec(session))
    env = sorted(arg.removeprefix("--env=") for arg in args if arg.startswith("--env"))
    assert env == sorted(
        [
            "HOME=/tmp",
            "TERM=xterm-256color",
            "CLAUDE_CONFIG_DIR=/pf/claude",
            "HTTPS_PROXY=http://127.0.0.1:18080",
            "HTTP_PROXY=http://127.0.0.1:18080",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
            "DISABLE_AUTOUPDATER=1",
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1",
        ]
    )
    assert secret == {}
    assert not any(arg.startswith(("-e", "--env-host", "--env-file")) for arg in args)


def test_api_key_is_passed_by_name_never_in_the_arguments(session: Path) -> None:
    # Covers: FR-SBX-008, TH-04
    args, secret = podman.create_args(make_spec(session, api_key=FAKE_KEY, credentials=None))
    assert "--env=ANTHROPIC_API_KEY" in args
    assert not any(FAKE_KEY in arg for arg in args)
    assert secret == {"ANTHROPIC_API_KEY": FAKE_KEY}
    assert FAKE_KEY not in repr(make_spec(session, api_key=FAKE_KEY))


@pytest.mark.parametrize("term", ["", None, "x" * 65, "xterm\nEVIL=1", "a b", "xterm;rm"])
def test_odd_term_becomes_the_default(session: Path, term: str | None) -> None:
    # Covers: FR-SBX-008
    args, _ = podman.create_args(make_spec(session, term=term))
    assert "--env=TERM=xterm-256color" in args


def test_mounts_workspace_read_only_config_credentials_binary(session: Path) -> None:
    # Covers: FR-SBX-001, FR-SBX-002, FR-SBX-007, FR-SBX-010 (part), FR-AUTH-006 (part)
    spec = make_spec(session)
    args, _ = podman.create_args(spec)
    base = session.parent.parent
    assert mounts(args) == [
        {"type": "bind", "source": str(spec.workspace), "destination": "/workspace"},
        {
            "type": "bind",
            "source": str(spec.workspace / "docs/spec.md"),
            "destination": "/workspace/docs/spec.md",
            "ro": "true",
        },
        {"type": "bind", "source": str(base / "claude"), "destination": "/pf/claude"},
        {
            "type": "bind",
            "source": str(base / "creds.json"),
            "destination": "/pf/claude/.credentials.json",
        },
        {
            "type": "bind",
            "source": str(base / "claude-bin"),
            "destination": "/pf/bin/claude",
            "ro": "true",
        },
        {
            "type": "bind",
            "source": str(podman.HOSTS_FILE),
            "destination": "/etc/hosts",
            "ro": "true",
        },
    ]
    assert not any(arg == "-v" or arg.startswith(("--volume", "-v")) for arg in args)


def test_our_hosts_file_names_only_localhost() -> None:
    # Covers: TH-01, FR-SBX-002
    lines = [line.split() for line in podman.HOSTS_FILE.read_text().splitlines()]
    assert [words[0] for words in lines] == ["127.0.0.1", "::1"]
    assert all("localhost" in name or "loopback" in name for w in lines for name in w[1:])


def test_gateway_folder_is_never_in_the_agent_container(session: Path) -> None:
    # Covers: FR-NET-001 (part), TH-09 (part)
    args, _ = podman.create_args(make_spec(session))
    gateway = str(session.parent.parent / "gw")
    assert not any(gateway in arg for arg in args)


def test_odd_names_survive_quoting(session: Path) -> None:
    # Covers: FR-SBX-007, TH-16 (part)
    name = 'a:b,c"d=e'
    (session / "workspace" / name).write_text("x")
    args, _ = podman.create_args(make_spec(session, read_only=(name,)))
    ro = next(entry for entry in mounts(args) if entry.get("ro"))
    assert ro["source"] == str(session / "workspace" / name)
    assert ro["destination"] == f"/workspace/{name}"


def test_read_only_symlink_is_not_mounted(session: Path) -> None:
    # Covers: FR-SBX-002, TH-14 (part)
    os.symlink("../../../creds.json", session / "workspace" / "link")
    args, _ = podman.create_args(make_spec(session, read_only=("link",)))
    read_only = [entry["destination"] for entry in mounts(args) if entry.get("ro")]
    assert read_only == ["/pf/bin/claude", "/etc/hosts"]


@pytest.mark.parametrize("make", ["parent_link", "missing", "folder", "dotdot", "absolute"])
def test_bad_read_only_paths_stop_the_session(session: Path, make: str) -> None:
    # Covers: FR-SBX-002, FR-SBX-007, TH-14 (part)
    work = session / "workspace"
    target = session.parent.parent / "outside"
    target.mkdir()
    (target / "f").write_text("secret")
    relpath = {
        "parent_link": "up/f",
        "missing": "nothere",
        "folder": "docs",
        "dotdot": "../x",
        "absolute": "/etc/passwd",
    }[make]
    if make == "parent_link":
        os.symlink(str(target), work / "up")
    with pytest.raises(ProjectFenceError) as caught:
        podman.create_args(make_spec(session, read_only=(relpath,)))
    assert caught.value.category is Category.SANDBOX


@pytest.mark.parametrize("which", ["workspace", "claude_config", "credentials", "claude_binary"])
def test_symlinked_own_paths_stop_the_session(session: Path, which: str) -> None:
    # Covers: FR-SBX-002
    spec = make_spec(session)
    path: Path = getattr(spec, which)
    moved = path.with_name(path.name + ".real")
    path.rename(moved)
    path.symlink_to(moved)
    with pytest.raises(ProjectFenceError):
        podman.create_args(spec)


def test_bad_session_id_is_refused(session: Path) -> None:
    # Covers: FR-SBX-002 (helper)
    with pytest.raises(ValueError):
        make_spec(session, session_id="../x")


# --- the relay container ---------------------------------------------------------------------


def test_a_sandbox_from_a_bad_id_is_refused(session: Path) -> None:
    # Covers: FR-SES-004 (helper)
    with pytest.raises(ValueError):
        podman.Sandbox.for_session("--all", session, {})


def test_relay_owns_the_namespaces_and_uses_the_default_image(session: Path) -> None:
    # Covers: FR-NET-001 (part), FR-SBX-014
    args = podman.relay_args(make_spec(session, image="docker.io/library/busybox:1.36"))
    agent = f"projectfence-{SID}"
    assert not any(arg.startswith("--network=container") for arg in args)
    for flag in (
        "--network=none",
        "--userns=keep-id",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--pull=never",
        "--http-proxy=false",
        *podman.RELAY_LIMITS,
        f"--name={agent}-relay",
        f"--label=projectfence.session={SID}",
    ):
        assert flag in args, flag
    assert podman.DEFAULT_IMAGE in args
    assert [(m["destination"], m.get("ro")) for m in mounts(args)] == [
        ("/pf/gw", "true"),
        ("/pf/relay.py", "true"),
        ("/etc/hosts", "true"),
    ]


# --- start, wait, stop -----------------------------------------------------------------------


def test_start_order_cwd_and_tracking(session: Path, fake: FakePodman) -> None:
    # Covers: FR-SBX-009, FR-SBX-013, TH-25 (part), NFR-REL-001 (part)
    spec = make_spec(session, api_key=FAKE_KEY, credentials=None)
    environ = {"HOME": "/home/u", "XDG_RUNTIME_DIR": "/run/user/1", "SECRET_TOKEN": "nope"}
    sandbox = podman.start(spec, environ, tracker=fake.tracker)
    # The agent is never initialized or started before the attach (T4.5 decision 7).
    assert fake.subs() == [f"image exists {podman.DEFAULT_IMAGE}", "run", "logs", "create"]
    agent, relay = f"projectfence-{SID}", f"projectfence-{SID}-relay"
    by_sub = {call.args[1]: call for call in fake.calls}
    assert by_sub["run"].pending == [relay]  # registered before it exists
    assert by_sub["create"].pending == [relay, agent]
    assert fake.attached[0].args == (
        "podman",
        "start",
        "--attach",
        "--detach-keys=",  # Ctrl+P Ctrl+Q must reach Claude Code (M4 review)
        "--interactive",
        agent,
    )
    assert fake.attached[0].pending == [relay, agent, f"{agent} terminal"]
    for call in [*fake.calls, *fake.attached]:
        assert Path(call.cwd) == session  # never the project, never our own folder
        assert "SECRET_TOKEN" not in call.env
        assert call.env.get("ANTHROPIC_API_KEY") == (FAKE_KEY if call.args[1] == "create" else None)
    assert podman.wait(sandbox) == 137  # from podman wait, not the attach's 7


def test_start_checks_both_images(session: Path, fake: FakePodman) -> None:
    # Covers: FR-SBX-014
    podman.start(
        make_spec(session, image="docker.io/library/busybox:1.36"), {}, tracker=fake.tracker
    )
    assert fake.subs()[:2] == [
        "image exists docker.io/library/busybox:1.36",
        f"image exists {podman.DEFAULT_IMAGE}",
    ]


@pytest.mark.parametrize("image", [None, "docker.io/library/busybox:1.36"])
def test_missing_image_stops_before_anything_exists(
    session: Path, fake: FakePodman, image: str | None
) -> None:
    # Covers: FR-SBX-014
    fake.missing_images = (image or podman.DEFAULT_IMAGE,)
    with pytest.raises(ProjectFenceError) as caught:
        podman.start(make_spec(session, image=image), {}, tracker=fake.tracker)
    assert ("update" in caught.value.fix) == (image is None)
    assert fake.tracker.pending() == []
    assert "create" not in fake.subs()


@pytest.mark.parametrize("step", ["run", "create"])
def test_failed_step_fails_closed_and_teardown_removes_agent_first(
    session: Path, fake: FakePodman, step: str
) -> None:
    # Covers: FR-SBX-009, NFR-REL-001 (part)
    fake.fail = step
    with pytest.raises(ProjectFenceError) as caught:
        podman.start(make_spec(session), {}, tracker=fake.tracker)
    assert caught.value.category is Category.SANDBOX
    assert fake.attached == []
    fake.calls.clear()
    assert fake.tracker.teardown() == []
    removed = [call.args[-1] for call in fake.calls]
    agent = f"projectfence-{SID}"
    assert removed == ([agent, f"{agent}-relay"] if step == "create" else [f"{agent}-relay"])


def test_relay_not_ready_fails_closed(
    session: Path, fake: FakePodman, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-NET-008 (part)
    fake.ready = False
    clock = iter(range(0, 1000, 5))
    monkeypatch.setattr(podman.time, "monotonic", lambda: next(clock))  # type: ignore[attr-defined]
    with pytest.raises(ProjectFenceError, match="relay was not ready"):
        podman.start(make_spec(session), {}, tracker=fake.tracker)
    assert fake.attached == []


def test_wait_or_end_returns_the_code_of_an_agent_that_exits(
    session: Path, fake: FakePodman
) -> None:
    # Covers: FR-NET-009 (part), FR-SES-003 (part)
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)
    fake.calls.clear()
    assert podman.wait_or_end(sandbox, threading.Event()) == 137
    assert fake.subs() == ["wait"]  # nothing was killed


def test_wait_or_end_returns_even_if_podman_hangs(
    session: Path, fake: FakePodman, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-NET-009 (part)
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)

    def hangs(*_: object, **__: object) -> Result:
        raise ProjectFenceError("podman did not answer", "fix", Category.SANDBOX)

    monkeypatch.setattr(podman, "run", hangs)
    ending = threading.Event()
    ending.set()
    assert podman.wait_or_end(sandbox, ending) == -1  # ``stop`` follows and removes it


@pytest.mark.parametrize("fail", ["", "kill"])
def test_wait_or_end_kills_the_container_not_the_terminal_client(
    session: Path, fake: FakePodman, fail: str
) -> None:
    # Covers: FR-NET-009, FR-SES-003 (part)
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)
    attached = sandbox.attached
    assert isinstance(attached, FakeAttached)
    attached.exited = False
    fake.calls.clear()
    fake.fail = fail
    ending = threading.Event()
    ending.set()
    assert podman.wait_or_end(sandbox, ending) == -1
    assert [call.args[1:] for call in fake.calls] == [
        ("kill", "--signal=KILL", f"projectfence-{SID}")
    ]
    assert attached.killed == 0  # so it can give the terminal back
    assert attached.asked == ([] if fail else [podman.KILLED_SECONDS])


def test_stop_removes_agent_then_relay_and_is_safe_twice(session: Path, fake: FakePodman) -> None:
    # Covers: NFR-REL-001
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)
    attached = sandbox.attached
    fake.calls.clear()
    podman.stop(sandbox)
    podman.stop(sandbox)
    agent = f"projectfence-{SID}"
    assert [call.args[1:] for call in fake.calls] == 2 * [
        ("rm", "--force", "--time=0", "--ignore", agent),
        ("rm", "--force", "--time=0", "--ignore", f"{agent}-relay"),
    ]
    assert isinstance(attached, FakeAttached) and attached.killed == 2
    assert fake.tracker.pending() == []


def test_failed_removal_is_a_cleanup_error(session: Path, fake: FakePodman) -> None:
    # Covers: NFR-REL-001, AGENTS golden rule 7 (helper)
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)
    fake.fail = "rm"
    with pytest.raises(ProjectFenceError) as caught:
        podman.stop(sandbox)
    assert caught.value.category is Category.CLEANUP
    assert fake.tracker.pending()  # still listed, so teardown reports it (exit 8)


# --- leftovers -------------------------------------------------------------------------------


def test_find_leftovers_only_our_names_and_labels(tmp_path: Path, fake: FakePodman) -> None:
    # Covers: FR-SES-004 (part), NFR-REL-004
    fake.ps_output = json.dumps(
        [
            {"Names": [f"projectfence-{SID}"], "Labels": {podman.LABEL: SID}},
            {"Names": [f"projectfence-{SID}-relay"], "Labels": {podman.LABEL: SID}},
            {"Names": ["someone-else"], "Labels": {podman.LABEL: SID}},
            {"Names": ["projectfence-../x"], "Labels": {podman.LABEL: "../x"}},
            {"Names": ["projectfence-zzzzzz"], "Labels": None},
            "junk",
        ]
    ).encode()
    found = podman.find_leftovers({}, tmp_path)
    assert found == {SID: (f"projectfence-{SID}", f"projectfence-{SID}-relay")}
    assert fake.calls[0].args[1:] == (
        "ps",
        "--all",
        "--filter=label=projectfence.session",
        "--format=json",
    )


def test_find_leftovers_fails_on_unreadable_output(tmp_path: Path, fake: FakePodman) -> None:
    # Covers: FR-SES-004 (helper)
    fake.ps_output = b"not json"
    with pytest.raises(ProjectFenceError):
        podman.find_leftovers({}, tmp_path)


@pytest.mark.parametrize("record", [b"", b"x\n", b"-1\n", b"1 2\n"])
def test_wait_falls_back_to_the_attach_code(session: Path, fake: FakePodman, record: bytes) -> None:
    # Covers: FR-SBX-009 (helper)
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)
    fake.wait_output = record
    assert podman.wait(sandbox) == 7
    waits = [call for call in fake.calls if call.args[1] == "wait"]
    assert waits[0].args[2:] == (f"projectfence-{SID}",) and Path(waits[0].cwd) == session


def test_wait_failure_falls_back_to_the_attach_code(session: Path, fake: FakePodman) -> None:
    # Covers: FR-SBX-009 (helper)
    sandbox = podman.start(make_spec(session), {}, tracker=fake.tracker)
    fake.fail = "wait"
    assert podman.wait(sandbox) == 7


def test_before_attach_runs_after_the_relay_and_before_the_agent(
    session: Path, fake: FakePodman
) -> None:
    # Covers: FR-SES-004 (helper)
    seen: list[list[str]] = []
    podman.start(
        make_spec(session),
        {},
        tracker=fake.tracker,
        before_attach=lambda: seen.append([*fake.subs(), *("attached" for _ in fake.attached)]),
    )
    assert seen == [[f"image exists {podman.DEFAULT_IMAGE}", "run", "logs", "create"]]


def test_failing_before_attach_never_starts_the_agent(session: Path, fake: FakePodman) -> None:
    # Covers: NFR-SEC-003 (part)
    def boom() -> None:
        raise OSError("record not written")

    with pytest.raises(OSError):
        podman.start(make_spec(session), {}, tracker=fake.tracker, before_attach=boom)
    assert fake.attached == []


def test_start_failure_carries_the_escaped_podman_output(
    session: Path, fake: FakePodman, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-USE-001 (part)
    def failing(args: Sequence[str], **kw: Any) -> Result:
        if args[1] == "create":
            noise = "".join(f"line {n}\n" for n in range(15))
            return Result(tuple(args), 125, b"", f"{noise}Error: bad{chr(0x1B)}[2J".encode())
        return fake.run(args, **kw)

    monkeypatch.setattr(podman, "run", failing)
    with pytest.raises(podman.StartFailed) as caught:
        podman.start(make_spec(session), {}, tracker=fake.tracker)
    lines = caught.value.tail.splitlines()
    assert len(lines) == podman.TAIL_LINES and lines[-1].startswith("Error: bad")
    assert chr(0x1B) not in caught.value.tail
    assert caught.value.exit_code == 6
