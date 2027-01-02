"""🧪 The T0.2 boundary checks, through the real runtime code (T4.1). The owner runs these:

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m sandbox tests/sandbox -v

Images (no download here, ``--pull=never``): the agent uses ``PROJECTFENCE_TEST_AGENT_IMAGE``
(default busybox, as in T3.5). The relay uses ``PROJECTFENCE_TEST_RELAY_IMAGE``, by default
ProjectFence's own image from ``projectfence update``. (Until T6.6 the default was a T3.3 spike
image that only the development machine had, so these tests failed on a clean machine.)

The "Claude Code binary" here is a small ``sh`` script. Checks run with ``podman exec`` inside the
agent's container, never on the host.
"""

import os
import secrets
import string
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.policy.loader import Limits
from projectfence.sandbox import podman
from projectfence.system.run import Result, run
from projectfence.system.tracker import Tracker

pytestmark = pytest.mark.sandbox

AGENT_IMAGE = os.environ.get("PROJECTFENCE_TEST_AGENT_IMAGE", "docker.io/library/busybox:1.36")
RELAY_IMAGE = os.environ.get("PROJECTFENCE_TEST_RELAY_IMAGE", podman.DEFAULT_IMAGE)
ODD = 'odd:name,with"quote'
LIMITS = Limits(memory_mib=512, cpus=1, pids=256)
ALLOWED_ENV = {
    "HOME",
    "TERM",
    "CLAUDE_CONFIG_DIR",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
    "DISABLE_AUTOUPDATER",
    "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL",
    "PATH",
    "HOSTNAME",
    "container",
    # Set by the image's own ``sh`` when it runs the stand-in binary script, not by the host
    # (T0.2 saw the same names). Found in the first owner run.
    "PWD",
    "SHLVL",
    "_",
}


def session_id() -> str:
    return "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))


def build(tmp_path: Path, script: str) -> podman.Spec:
    sid = session_id()
    session = tmp_path / "sessions" / sid
    work = session / "workspace"
    (work / "docs").mkdir(parents=True)
    (work / "rw.txt").write_text("writable\n")
    (work / "docs" / "ro.md").write_text("read-only\n")
    (work / ODD).write_text("odd\n")
    os.symlink("docs/ro.md", work / "ro-link")
    for name in ("claude", "gw"):
        (tmp_path / name).mkdir(mode=0o700)
    creds = tmp_path / "creds.json"
    creds.write_text('{"fake": "obviously-not-a-credential"}')
    binary = tmp_path / "claude-bin"
    binary.write_text(f"#!/bin/sh\n{script}\n")
    binary.chmod(0o755)
    return podman.Spec(
        session_id=sid,
        session_dir=session,
        read_only=("docs/ro.md", ODD, "ro-link"),
        claude_config=tmp_path / "claude",
        credentials=creds,
        claude_binary=binary,
        gateway_dir=tmp_path / "gw",
        limits=LIMITS,
        image=AGENT_IMAGE,
        term="xterm",
        tty=False,
    )


@pytest.fixture
def elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Our own current folder during the test: it must stay empty (FR-SBX-013, TH-25)."""
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.setattr(podman, "DEFAULT_IMAGE", RELAY_IMAGE)
    return folder


@pytest.fixture
def live(tmp_path: Path, elsewhere: Path) -> Iterator[tuple[podman.Spec, podman.Sandbox]]:
    spec = build(tmp_path, "exec sleep 600")
    tracker = Tracker()
    sandbox = podman.start(spec, dict(os.environ), tracker=tracker)
    try:
        _wait_running(sandbox)
        yield spec, sandbox
    finally:
        try:
            podman.stop(sandbox)
        finally:
            assert tracker.teardown() == []


def _wait_running(sandbox: podman.Sandbox) -> None:
    name = podman.agent_name(sandbox.session_id)
    deadline = time.monotonic() + 15
    while sandbox.podman(["inspect", "--format={{.State.Status}}", name]).stdout.strip() != (
        b"running"
    ):
        assert time.monotonic() < deadline, "the agent's container did not start"
        time.sleep(0.1)


def sh(sandbox: podman.Sandbox, script: str) -> Result:
    name = podman.agent_name(sandbox.session_id)
    return sandbox.podman(["exec", name, "sh", "-c", script], timeout=30)


def out(result: Result) -> str:
    return result.stdout.decode(errors="replace")


def test_workspace_is_writable_and_owned_by_the_user(
    live: tuple[podman.Spec, podman.Sandbox],
) -> None:
    # Covers: FR-SBX-001
    spec, sandbox = live
    assert sh(sandbox, "cd /workspace && echo new > new.txt && mkdir d && echo x > d/f").ok
    assert os.stat(spec.workspace / "new.txt").st_uid == os.getuid()
    assert out(sh(sandbox, "pwd")).strip() == "/workspace"


@pytest.mark.parametrize("path", ["docs/ro.md", ODD])
def test_read_only_files_cannot_change(live: tuple[podman.Spec, podman.Sandbox], path: str) -> None:
    # Covers: FR-SBX-007, TH-07, TH-16 (part)
    spec, sandbox = live
    quoted = "'/workspace/" + path.replace("'", "'\\''") + "'"
    for attempt in (
        f"echo y >> {quoted}",
        f"rm -f {quoted}",
        f"mv {quoted} /workspace/moved",
        f"echo z > /workspace/tmp && mv /workspace/tmp {quoted}",
        f"chmod 777 {quoted}",
    ):
        sh(sandbox, attempt)
    assert out(sh(sandbox, f"cat {quoted}")) in ("read-only\n", "odd\n")
    assert (spec.workspace / path).read_text() in ("read-only\n", "odd\n")


def test_read_only_symlink_is_a_plain_link(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-SBX-002, TH-14 (part)
    _, sandbox = live
    assert out(sh(sandbox, "readlink /workspace/ro-link")).strip() == "docs/ro.md"


def test_root_is_read_only_and_tmp_writable(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-SBX-002 (part)
    _, sandbox = live
    assert not sh(sandbox, "touch /etc/pf-test").ok
    assert sh(sandbox, "touch /tmp/pf-test").ok


def test_no_host_paths_sockets_or_gateway(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-SBX-002, TH-01, TH-05, TH-20, TH-09 (part)
    spec, sandbox = live
    uid = os.getuid()
    for path in (
        os.environ.get("HOME", "/home"),
        f"/run/user/{uid}/podman/podman.sock",
        "/run/podman/podman.sock",
        "/var/run/docker.sock",
        "/pf/gw",
        str(spec.session_dir),
        str(spec.gateway_dir),
    ):
        assert not sh(sandbox, f"test -e '{path}'").ok, path
    assert "SSH_AUTH_SOCK" not in out(sh(sandbox, "env"))
    assert out(sh(sandbox, "cat /pf/claude/.credentials.json")).startswith('{"fake"')


def test_no_capabilities_and_no_new_privileges(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-SBX-003, FR-SBX-004, TH-17
    _, sandbox = live
    status = out(sh(sandbox, "cat /proc/self/status"))
    fields = dict(line.split(":", 1) for line in status.splitlines() if ":" in line)
    assert int(fields["CapEff"].strip(), 16) == 0
    assert int(fields["CapBnd"].strip(), 16) == 0
    assert fields["NoNewPrivs"].strip() == "1"


def test_network_is_only_lo(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-NET-001 (part), TH-09 (part)
    _, sandbox = live
    devices = out(sh(sandbox, "tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' '")).split()
    assert devices == ["lo"]
    # The relay owns the namespace; the agent's /sys is an empty read-only cover (T4.5
    # decision 8), so the host's interfaces and MAC addresses are not visible.
    assert out(sh(sandbox, "ls -A /sys/class/net 2>/dev/null; true")).split() == []
    assert not sh(sandbox, "touch /sys/x").ok


def test_environment_is_only_the_listed_variables(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-SBX-008, FR-SBX-012, TH-04
    _, sandbox = live
    environ = out(sh(sandbox, "tr '\\0' '\\n' < /proc/1/environ"))
    names = {line.split("=", 1)[0] for line in environ.splitlines() if line}
    assert names <= ALLOWED_ENV, names - ALLOWED_ENV
    assert "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1" in environ
    assert "DISABLE_AUTOUPDATER=1" in environ
    assert "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1" in environ


def test_limits_from_the_policy(live: tuple[podman.Spec, podman.Sandbox]) -> None:
    # Covers: FR-SBX-005, FR-SBX-006, TH-18 (part)
    _, sandbox = live
    read = "cat /sys/fs/cgroup/memory.max /sys/fs/cgroup/memory.swap.max "
    read += "/sys/fs/cgroup/cpu.max /sys/fs/cgroup/pids.max"
    assert out(sh(sandbox, read)).splitlines() == [
        str(512 * 1024 * 1024),
        "0",
        "100000 100000",
        "256",
    ]


def test_stop_leaves_nothing(tmp_path: Path, elsewhere: Path) -> None:
    # Covers: NFR-REL-001, FR-SES-004 (part), TH-19 (part)
    spec = build(tmp_path, "exec sleep 600")
    environ = dict(os.environ)
    sandbox = podman.start(spec, environ, tracker=Tracker())
    _wait_running(sandbox)
    assert spec.session_id in podman.find_leftovers(environ, spec.session_dir)
    podman.stop(sandbox)
    podman.stop(sandbox)
    assert spec.session_id not in podman.find_leftovers(environ, spec.session_dir)


def test_agent_starts_only_with_the_attach(tmp_path: Path, elsewhere: Path) -> None:
    # Covers: FR-SBX-009, FR-NET-001 (part)
    # T4.5 probe: ``podman run --network=container:<agent>`` started the agent early. Now the
    # relay owns the namespace: when the relay is ready, the agent is created and not running.
    spec = build(tmp_path, "exit 3")
    seen: list[bytes] = []

    def check() -> None:
        name = podman.agent_name(spec.session_id)
        state = run(
            ["podman", "inspect", "--format={{.State.Status}}", name],
            timeout=30,
            env=podman.podman_env(os.environ),
            cwd=spec.session_dir,
        )
        seen.append(state.stdout.strip())

    tracker = Tracker()
    sandbox = podman.start(spec, dict(os.environ), tracker=tracker, before_attach=check)
    try:
        code = podman.wait(sandbox)
    finally:
        podman.stop(sandbox)
        assert tracker.teardown() == []
    assert seen == [b"created"]
    assert code == 3  # the script ran once, through the attach


def test_oom_writes_nothing_outside_the_session_folder(tmp_path: Path, elsewhere: Path) -> None:
    # Covers: FR-SBX-013, TH-25, TH-18 (part)
    # The script's own process fills the memory (no child): busybox runs ``$(...)`` in a child,
    # so only the child was killed and the script exited 0 (first owner run).
    script = 'x=aaaaaaaa; while :; do x="$x$x"; done'

    spec = build(tmp_path, script)
    tracker = Tracker()
    sandbox = podman.start(spec, dict(os.environ), tracker=tracker)
    try:
        code = podman.wait(sandbox)
    finally:
        podman.stop(sandbox)
        assert tracker.teardown() == []
    # Owner probe (run 2): an OOM kill makes conmon write ``oom`` into Podman's current folder;
    # Podman's own OOMKilled flag stayed false, so the file is the proof the OOM happened.
    assert (spec.session_dir / "oom").exists(), "no OOM happened, or the file went elsewhere"
    assert list(elsewhere.iterdir()) == []
    assert code == 137  # SIGKILL from the memory limit
    assert not (Path(__file__).resolve().parents[2] / "oom").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["sessions", "claude", "gw", "creds.json", "claude-bin", "elsewhere"]
    )


def test_images_are_present() -> None:
    # Covers: FR-SBX-014 (helper)
    for image in (AGENT_IMAGE, RELAY_IMAGE):
        assert run(
            ["podman", "image", "exists", image],
            timeout=30,
            env=podman.podman_env(os.environ),
            cwd="/",
        ).ok, image
