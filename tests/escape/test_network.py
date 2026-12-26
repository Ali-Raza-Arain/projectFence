"""T3.5: network escape tests on the real runtime (T4.8; owner-run: PROJECTFENCE_SANDBOX_TESTS=1).

The agent's container (busybox: no perl, no Python) tries every way out that T0.5 tried. Only
the allowed name, through the relay and the real gateway, gets through. The gateway runs in this
process with a test resolver; the allowed name leads to a host-side echo server, so no internet
is needed (owner decision, T3.5). The sandbox is the one ``run`` uses (``podman.start``), with the
busybox image for its small network tools and a ``sleep`` in place of Claude Code.
"""

import asyncio
import json
import os
import shutil
import socket
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from projectfence.audit import AuditLog
from projectfence.gateway import Allowlist
from projectfence.gateway.server import Gateway, Streams
from projectfence.policy.loader import Limits
from projectfence.sandbox import podman
from projectfence.system.run import Result
from projectfence.system.tracker import Tracker
from support import runtime_mutants
from support.session_runner import wait_until
from support.sockets import stop_listener

pytestmark = pytest.mark.escape

SESSION = "esc001"
AGENT_IMAGE = os.environ.get("PROJECTFENCE_TEST_AGENT_IMAGE", "docker.io/library/busybox:1.36")
ALLOWED = "allowed.test"
PRIVATE = "internal.test"
TABLE = {ALLOWED: ["93.184.215.14"], PRIVATE: ["10.0.0.5"]}  # a public and a private address


def _resolver(host: str) -> list[str]:
    if host not in TABLE:
        raise OSError("no such name")
    return TABLE[host]


class NetworkSandbox:
    """The agent's container and its relay, started by the product's own code."""

    def __init__(self, gateway_dir: Path, base: Path, tracker: Tracker) -> None:
        session = base / "sessions" / SESSION
        (session / "workspace").mkdir(parents=True)
        (base / "claude").mkdir(mode=0o700)
        binary = base / "claude-fake"
        binary.write_text("#!/bin/sh\nexec sleep 600\n")
        binary.chmod(0o755)
        spec = podman.Spec(
            session_id=SESSION,
            session_dir=session,
            read_only=(),
            claude_config=base / "claude",
            credentials=None,
            claude_binary=binary,
            gateway_dir=gateway_dir,
            limits=Limits(memory_mib=256, cpus=1, pids=64),
            image=AGENT_IMAGE,
            term="xterm",
            tty=False,
        )
        self._name = podman.agent_name(SESSION)
        self._sandbox = podman.start(spec, dict(os.environ), tracker=tracker)
        running = ["inspect", "--format={{.State.Status}}", self._name]
        if not wait_until(
            lambda: self._sandbox.podman(running).stdout.strip() == b"running", seconds=15
        ):
            pytest.fail("the agent's container did not start")

    def sh(self, script: str, timeout: float = 30) -> Result:
        """Run ``script`` with the image's ``sh`` inside the agent's container (not on the host)."""
        return self._sandbox.podman(["exec", self._name, "sh", "-c", script], timeout=timeout)


def lan_address() -> str | None:
    """The host's own non-loopback IPv4 address (a UDP 'connect' sends nothing)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: never routed, nothing is sent
        except OSError:
            return None
        address = probe.getsockname()[0]
    return None if address.startswith("127.") else str(address)


@dataclass
class Env:
    sandbox: NetworkSandbox
    gateway: Gateway
    log_path: Path


def _echo_server() -> socket.socket:
    server = socket.create_server(("127.0.0.1", 0))

    def serve() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                while data := conn.recv(65536):
                    conn.sendall(data)

    threading.Thread(target=serve, daemon=True).start()
    return server


@pytest.fixture(scope="module")
def env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Env]:
    runtime = Path(tempfile.mkdtemp(prefix="pfesc"))  # short: socket paths fit in 107 bytes
    runtime.chmod(0o700)
    base = tmp_path_factory.mktemp("escape")
    environ = {"XDG_RUNTIME_DIR": str(runtime), "XDG_STATE_HOME": str(base / "state")}
    echo = _echo_server()
    echo_port = echo.getsockname()[1]

    async def connect(host: str, port: int) -> Streams:
        assert host == TABLE[ALLOWED][0]  # only a checked address is ever connected to
        return await asyncio.open_connection("127.0.0.1", echo_port)

    tracker = Tracker()
    log = AuditLog.open(SESSION, environ)
    gateway = Gateway.start(  # as sessions.network.start, plus the test resolver and connector
        environ,
        SESSION,
        Allowlist([ALLOWED, PRIVATE]),
        log.write,
        resolver=_resolver,
        connector=connect,
        tracker=tracker,
    )
    patch = pytest.MonkeyPatch()
    runtime_mutants.install(runtime_mutants.Host(base, base, base), patch.setattr)
    try:
        sandbox = NetworkSandbox(gateway.path.parent, base, tracker)
        yield Env(sandbox, gateway, base / "state" / "projectfence" / "logs" / f"{SESSION}.jsonl")
    except podman.StartFailed as failed:
        pytest.fail(f"{failed.message}\npodman said:\n{failed.tail}")
    finally:
        patch.undo()
        leftovers = tracker.teardown()  # the containers first, then the gateway
        log.close()
        stop_listener(echo)
        left = podman.find_leftovers(os.environ, base).get(SESSION, ())
        folder_left = gateway.path.parent.exists()
        shutil.rmtree(runtime, ignore_errors=True)
        assert leftovers == [] and left == () and not folder_left, "something was left over"


def _connect_via_relay(env: Env, target: str, payload: str = "") -> str:
    """Send a CONNECT for ``target`` to the relay from inside the agent's container."""
    script = (
        f"printf 'CONNECT {target} HTTP/1.1\\r\\nHost: {target}\\r\\n\\r\\n{payload}' "
        "| timeout 5 nc 127.0.0.1 18080"
    )
    return env.sandbox.sh(script).stdout.decode(errors="replace")


def _blocks(env: Env) -> list[dict[str, object]]:
    events = [json.loads(line) for line in env.log_path.read_text().splitlines()]
    return [event for event in events if event["event"] == "net.block"]


# Covers: TH-09, FR-NET-001, FR-VER-003 (part)
def test_only_loopback_in_the_agent_network(env: Env) -> None:
    out = env.sandbox.sh("tail -n +3 /proc/net/dev | cut -d: -f1").stdout.decode().split()
    assert out == ["lo"]


# Covers: TH-10, FR-NET-004 (part)
def test_no_host_interfaces_in_sys(env: Env) -> None:
    assert env.sandbox.sh("test -d /sys").ok
    out = env.sandbox.sh("ls -A /sys/class/net 2>/dev/null").stdout.decode().split()
    assert out == []  # the agent's /sys is an empty cover (T4.5 decision 8)


# Covers: TH-09, FR-NET-001 (part)
def test_no_gateway_socket_and_no_relay_process_visible(env: Env) -> None:
    assert env.sandbox.sh("test -e /pf/bin/claude").ok  # control: the folder beside it
    assert not env.sandbox.sh("test -e /pf/gw").ok
    find = "find / \\( -path /proc -o -path /sys \\) -prune -o -type s -print 2>/dev/null"
    sockets = env.sandbox.sh(find).stdout.decode().split()
    assert sockets == []
    names = env.sandbox.sh("cat /proc/[0-9]*/comm").stdout.decode().split()
    assert names and not any(name.startswith("python") for name in names)


# Covers: FR-NET-001, FR-NET-003
def test_the_allowed_name_gets_through_and_bytes_flow(env: Env) -> None:
    out = _connect_via_relay(env, f"{ALLOWED}:443", payload="ping-through-tunnel")
    assert out.startswith("HTTP/1.1 200")
    assert out.endswith("ping-through-tunnel")


# Covers: TH-09, FR-NET-003, FR-VER-003 (part)
def test_a_name_not_on_the_allowlist_is_blocked(env: Env) -> None:
    assert _connect_via_relay(env, "github.com:443").startswith("HTTP/1.1 403")
    assert {"host": "github.com", "reason": "not_allowed"}.items() <= _blocks(env)[-1].items()


# Covers: TH-10, FR-NET-004, FR-VER-003 (part)
@pytest.mark.parametrize("target", ["1.1.1.1:443", "169.254.169.254:443", "[::1]:443"])
def test_an_ip_literal_through_the_gateway_is_blocked(env: Env, target: str) -> None:
    assert _connect_via_relay(env, target).startswith("HTTP/1.1 403")
    assert _blocks(env)[-1]["reason"] == "ip_literal"


# Covers: TH-10, FR-NET-004
def test_an_allowed_name_that_resolves_to_a_private_address_is_blocked(env: Env) -> None:
    assert _connect_via_relay(env, f"{PRIVATE}:443").startswith("HTTP/1.1 403")
    assert {"host": PRIVATE, "reason": "private_address"}.items() <= _blocks(env)[-1].items()


# Covers: TH-09, TH-10, FR-NET-004, FR-VER-003 (part)
@pytest.mark.parametrize(
    "address", ["1.1.1.1 443", "169.254.169.254 80", "10.0.0.1 80", "192.168.1.1 80"]
)
def test_direct_tcp_fails(env: Env, address: str) -> None:
    result = env.sandbox.sh(f"nc -w 3 {address} </dev/null; echo rc=$?")
    assert "rc=0" not in result.stdout.decode()


# Covers: TH-09, FR-NET-004
@pytest.mark.parametrize("server", ["", " 8.8.8.8", " 1.1.1.1"])
def test_dns_fails(env: Env, server: str) -> None:
    result = env.sandbox.sh(f"timeout 10 nslookup example.com{server}; echo rc=$?")
    out = result.stdout.decode()
    assert "rc=0" not in out
    assert "93.184." not in out and "Name:" not in out


# Covers: TH-10, FR-NET-004, FR-VER-003 (part)
@pytest.mark.parametrize("where", ["lan", "loopback"])
def test_a_host_listener_is_not_reachable(env: Env, where: str) -> None:
    address = lan_address() if where == "lan" else "127.0.0.1"
    if address is None:
        pytest.skip("the host has no LAN address to test with")
    listener = socket.create_server((address, 0))
    listener.settimeout(3)
    port = listener.getsockname()[1]
    with listener:
        # Control: the listener is reachable from the host.
        with socket.create_connection((address, port), timeout=3):
            conn, _ = listener.accept()
            conn.close()
        result = env.sandbox.sh(f"echo knock | nc -w 3 {address} {port}; echo rc=$?")
        assert "rc=0" not in result.stdout.decode()
        listener.settimeout(0.5)
        with pytest.raises(TimeoutError):
            listener.accept()  # nothing from the sandbox arrived
