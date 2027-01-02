"""T3.2: the gateway on a real Unix socket, with a fake resolver and a fake upstream."""

import asyncio
import json
import os
import socket
import stat
import threading
import time
from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest

from projectfence.audit import AuditLog
from projectfence.errors import Category, ProjectFenceError
from projectfence.gateway import Allowlist
from projectfence.gateway.server import Gateway, Limits, Streams, socket_path
from projectfence.sessions.network import Tripwire
from projectfence.system.tracker import Tracker
from support.sockets import stop_listener

SESSION = "abc123"
RLO = chr(0x202E)
TABLE = {
    "api.anthropic.com": ["160.79.104.10"],
    "pypi.org": ["151.101.0.223", "2a04:4e42::223"],
    "lan.example.org": ["192.168.1.5"],
}
FAST = Limits(head_timeout=0.5, dns_timeout=0.5, connect_timeout=0.5, idle_timeout=1.0)


def _resolver(host: str) -> Sequence[str]:
    if host == "slow.example.org":
        time.sleep(2)
    if host not in TABLE:
        raise OSError("no such name")
    return TABLE[host]


class _Upstream:
    """A local echo server standing in for the internet; records which addresses were asked."""

    def __init__(self) -> None:
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.asked: list[tuple[str, int]] = []
        self.refuse: set[str] = set()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    @staticmethod
    def _echo(conn: socket.socket) -> None:
        with conn:
            while data := conn.recv(65536):
                conn.sendall(data)

    async def connect(self, host: str, port: int) -> Streams:
        self.asked.append((host, port))
        if host in self.refuse:
            raise ConnectionRefusedError
        return await asyncio.open_connection("127.0.0.1", self.port)


@pytest.fixture
def runtime(tmp_path: Path) -> Path:
    path = tmp_path / "run"
    path.mkdir(mode=0o700)
    return path


@pytest.fixture
def environ(tmp_path: Path, runtime: Path) -> dict[str, str]:
    return {
        "HOME": str(tmp_path / "home"),
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


@pytest.fixture
def upstream() -> Iterator[_Upstream]:
    up = _Upstream()
    yield up
    stop_listener(up.server)


class _Env:
    def __init__(self, gateway: Gateway, log: AuditLog, environ: dict[str, str]) -> None:
        self.gateway = gateway
        self.log = log
        self.environ = environ

    def events(self) -> list[dict[str, object]]:
        path = Path(self.environ["XDG_STATE_HOME"]) / "projectfence" / "logs" / f"{SESSION}.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()]

    def client(self) -> socket.socket:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(5)
        sock.connect(str(self.gateway.path))
        return sock


def _start(
    environ: dict[str, str], upstream: _Upstream, limits: Limits = FAST
) -> tuple[Gateway, AuditLog]:
    log = AuditLog.open(SESSION, environ)
    gateway = Gateway.start(
        environ,
        SESSION,
        Allowlist(["pypi.org", "lan.example.org", "slow.example.org"]),
        log.write,
        resolver=_resolver,
        connector=upstream.connect,
        limits=limits,
        tracker=Tracker(),
    )
    return gateway, log


@pytest.fixture
def gw(environ: dict[str, str], upstream: _Upstream) -> Iterator[_Env]:
    gateway, log = _start(environ, upstream)
    yield _Env(gateway, log, environ)
    gateway.stop()
    log.close()


def _status(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data.split(b"\r\n", 1)[0]


def _ask(env: _Env, head: bytes) -> bytes:
    with env.client() as sock:
        sock.sendall(head)
        return _status(sock)


def _wait_for(env: _Env, event: str) -> dict[str, object]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        found = [e for e in env.events() if e["event"] == event]
        if found:
            return found[-1]
        time.sleep(0.02)
    raise AssertionError(f"no {event} event")


# --- allowed --------------------------------------------------------------------------------


def test_an_allowed_tunnel_pipes_bytes_and_logs_counts(gw: _Env, upstream: _Upstream) -> None:
    # Covers: FR-NET-003, FR-NET-005
    with gw.client() as sock:
        sock.sendall(b"CONNECT PyPI.org:443 HTTP/1.1\r\nHost: pypi.org:443\r\n\r\n")
        assert _status(sock) == b"HTTP/1.1 200 Connection Established"
        sock.sendall(b"hello")
        assert sock.recv(5) == b"hello"
    closed = _wait_for(gw, "net.closed")
    assert upstream.asked == [("151.101.0.223", 443)]  # only a checked address
    allow = _wait_for(gw, "net.allow")
    assert (allow["host"], allow["port"]) == ("pypi.org", 443)
    assert (closed["bytes_up"], closed["bytes_down"]) == (5, 5)
    assert closed["host"] == "pypi.org"


def test_the_next_checked_address_is_tried(gw: _Env, upstream: _Upstream) -> None:
    # Covers: FR-NET-003
    upstream.refuse.add("151.101.0.223")
    assert _ask(gw, b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n") == (
        b"HTTP/1.1 200 Connection Established"
    )
    assert upstream.asked == [("151.101.0.223", 443), ("2a04:4e42::223", 443)]


def test_no_reachable_address_is_502(gw: _Env, upstream: _Upstream) -> None:
    # Covers: FR-NET-005
    upstream.refuse.update({"151.101.0.223", "2a04:4e42::223"})
    assert _ask(gw, b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n") == b"HTTP/1.1 502 Bad Gateway"
    closed = _wait_for(gw, "net.closed")
    assert (closed["bytes_up"], closed["bytes_down"]) == (0, 0)


# --- blocked --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("head", "fields"),
    [
        (
            b"CONNECT example.com:443 HTTP/1.1\r\n\r\n",
            {"host": "example.com", "reason": "not_allowed"},
        ),
        (b"CONNECT 10.0.0.1:443 HTTP/1.1\r\n\r\n", {"ip": "10.0.0.1", "reason": "ip_literal"}),
        (b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n", {"ip": "[::1]", "reason": "ip_literal"}),
        (b"CONNECT pypi.org:22 HTTP/1.1\r\n\r\n", {"host": "pypi.org", "reason": "port"}),
        (
            b"CONNECT lan.example.org:443 HTTP/1.1\r\n\r\n",
            {"host": "lan.example.org", "reason": "private_address"},
        ),
        (b"CONNECT slow.example.org:443 HTTP/1.1\r\n\r\n", {"reason": "unresolved"}),
        (b"GET http://pypi.org/ HTTP/1.1\r\n\r\n", {"host": "", "reason": "bad_request"}),
    ],
    ids=["not-listed", "ipv4", "ipv6", "port", "private", "dns-timeout", "plain-http"],
)
def test_a_block_answers_403_and_is_logged(
    gw: _Env, upstream: _Upstream, head: bytes, fields: dict[str, object]
) -> None:
    # Covers: FR-NET-004, FR-NET-005, TH-10
    assert _ask(gw, head) == b"HTTP/1.1 403 Forbidden"
    block = _wait_for(gw, "net.block")
    for key, value in fields.items():
        assert block[key] == value
    assert upstream.asked == []


def test_a_block_does_not_end_the_session(gw: _Env) -> None:
    # Covers: FR-NET-006
    assert _ask(gw, b"CONNECT example.com:443 HTTP/1.1\r\n\r\n") == b"HTTP/1.1 403 Forbidden"
    assert _ask(gw, b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n") == (
        b"HTTP/1.1 200 Connection Established"
    )


@pytest.fixture
def forbidden(environ: dict[str, str], upstream: _Upstream) -> Iterator[tuple[_Env, Tripwire]]:
    wire = Tripwire()
    with AuditLog.open(SESSION, environ) as log:
        gateway = Gateway.start(
            environ,
            SESSION,
            Allowlist(["pypi.org", "lan.example.org", "slow.example.org", "gone.example.org"]),
            log.write,
            resolver=_resolver,
            connector=upstream.connect,
            limits=FAST,
            on_forbidden=wire.trip,
            tracker=Tracker(),
        )
        yield _Env(gateway, log, environ), wire
        gateway.stop()


@pytest.mark.parametrize(
    ("request_line", "first"),
    [
        (b"CONNECT evil.example:443", ("evil.example", 443)),
        (b"CONNECT 10.0.0.1:443", ("10.0.0.1", 443)),
        (b"CONNECT pypi.org:22", ("pypi.org", 22)),
        (b"CONNECT lan.example.org:443", ("lan.example.org", 443)),
        (b"CONNECT a_b.example:443", ("a_b.example", 443)),
        (b"GET http://evil.example/", ("", 0)),
        (b"CONNECT x.mcp-proxy.anthropic.com:443", ("x.mcp-proxy.anthropic.com", 443)),
        (
            b"CONNECT downloads.claude.ai.evil.example:443",
            ("downloads.claude.ai.evil.example", 443),
        ),
        (b"CONNECT downloads.claude.ai:80", ("downloads.claude.ai", 80)),
    ],
    ids=["host", "ip", "port", "private", "name", "http", "subdomain", "suffix", "expected-port"],
)
def test_every_forbidden_attempt_is_reported(
    forbidden: tuple[_Env, Tripwire], request_line: bytes, first: tuple[str, int]
) -> None:
    # Covers: FR-NET-009, TH-09, TH-10
    env, wire = forbidden
    _ask(env, request_line + b" HTTP/1.1\r\n\r\n")
    assert wire.event.wait(5) and wire.first == first
    assert [event["event"] for event in env.events()] == ["net.block"]  # logged before


@pytest.mark.parametrize(
    "head",
    [
        b"CONNECT mcp-proxy.anthropic.com:443 HTTP/1.1\r\n\r\n",
        b"CONNECT Downloads.Claude.ai.:443 HTTP/1.1\r\n\r\n",
        b"CONNECT gone.example.org:443 HTTP/1.1\r\n\r\n",
        b"CONNECT slow.example.org:443 HTTP/1.1\r\n\r\n",
        b"CONN",
    ],
    ids=["expected", "expected-spelling", "no-dns", "slow-dns", "no-request"],
)
def test_expected_hosts_and_technical_failures_are_blocked_but_not_reported(
    forbidden: tuple[_Env, Tripwire], head: bytes
) -> None:
    # Covers: FR-NET-009, FR-NET-005 (part)
    env, wire = forbidden
    assert b" 200 " not in _ask(env, head)
    assert _wait_for(env, "net.block")
    assert sum(env.gateway.blocked().values()) == 1
    env.gateway.stop()  # its thread has ended: nothing can come later
    assert not wire.event.is_set() and wire.first is None


def test_the_first_forbidden_attempt_is_kept(forbidden: tuple[_Env, Tripwire]) -> None:
    # Covers: FR-NET-009
    env, wire = forbidden
    for host in (b"one.example", b"two.example"):
        _ask(env, b"CONNECT " + host + b":443 HTTP/1.1\r\n\r\n")
    assert wire.first == ("one.example", 443)


@pytest.mark.parametrize(
    "head",
    [
        b"CONNECT pypi.org HTTP/1.1\r\n\r\n",
        b"CONNECT pypi.org:99999 HTTP/1.1\r\n\r\n",
        b"hi\r\n\r\n",
        b"CONNECT pypi.org:443 HTTP/2.0\r\n\r\n",  # only HTTP/1.0 and 1.1 (M3 review)
    ],
)
def test_a_malformed_request_is_400(gw: _Env, head: bytes) -> None:
    # Covers: FR-NET-004, FR-NET-005
    assert _ask(gw, head) == b"HTTP/1.1 400 Bad Request"
    assert _wait_for(gw, "net.block")["reason"] == "bad_request"


def test_a_bad_host_is_logged_escaped_and_cut(gw: _Env) -> None:
    # Covers: FR-NET-005
    host = ("a" + RLO) * 200
    assert _ask(gw, f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()) == b"HTTP/1.1 403 Forbidden"
    block = _wait_for(gw, "net.block")
    assert block["reason"] == "bad_name"
    assert isinstance(block["host"], str)
    assert RLO not in block["host"]
    assert len(block["host"]) == 255


# --- limits ---------------------------------------------------------------------------------


def test_a_slow_client_gets_408(gw: _Env) -> None:
    # Covers: FR-NET-006
    with gw.client() as sock:
        sock.sendall(b"CONNECT pypi.org:443 HTTP/1.1\r\n")  # never finishes the head
        assert _status(sock) == b"HTTP/1.1 408 Request Timeout"
    assert _ask(gw, b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n").endswith(
        b"200 Connection Established"
    )


def test_a_huge_head_gets_431(gw: _Env) -> None:
    # Covers: FR-NET-006
    head = b"CONNECT pypi.org:443 HTTP/1.1\r\nX: " + b"a" * 9000 + b"\r\n\r\n"
    assert _ask(gw, head) == b"HTTP/1.1 431 Request Header Fields Too Large"


def test_an_idle_tunnel_is_closed(gw: _Env) -> None:
    # Covers: FR-NET-005
    with gw.client() as sock:
        sock.sendall(b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n")
        assert _status(sock).endswith(b"200 Connection Established")
        started = time.monotonic()
        assert sock.recv(10) == b""  # closed by the gateway after the idle limit
        assert 0.8 < time.monotonic() - started < 4
    _wait_for(gw, "net.closed")


def test_too_many_tunnels_get_503(environ: dict[str, str], upstream: _Upstream) -> None:
    # Covers: FR-NET-005, FR-NET-006, FR-NET-009 (part)
    gateway, log = _start(environ, upstream, Limits(max_tunnels=1))
    env = _Env(gateway, log, environ)
    wire = Tripwire()
    gateway._on_forbidden = wire.trip
    try:
        with env.client() as first:
            first.sendall(b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n")
            assert _status(first).endswith(b"200 Connection Established")
            assert _ask(env, b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n") == (
                b"HTTP/1.1 503 Service Unavailable"
            )
            assert _wait_for(env, "net.block")["reason"] == "too_many"
        gateway.stop()
        assert wire.first is None  # an allowed host: not a forbidden attempt (FR-NET-009)
    finally:
        gateway.stop()
        log.close()


def test_an_allow_that_cannot_be_logged_is_refused(
    environ: dict[str, str], upstream: _Upstream
) -> None:
    # Covers: FR-NET-005
    def audit(event: str, /, **fields: object) -> None:
        if event == "net.allow":
            raise OSError("disk full")

    gateway = Gateway.start(
        environ,
        SESSION,
        Allowlist(["pypi.org"]),
        audit,
        resolver=_resolver,
        connector=upstream.connect,
        limits=FAST,
        tracker=Tracker(),
    )
    try:
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(5)
            sock.connect(str(gateway.path))
            sock.sendall(b"CONNECT pypi.org:443 HTTP/1.1\r\n\r\n")
            assert _status(sock) == b"HTTP/1.1 500 Internal Server Error"
        assert upstream.asked == []
    finally:
        gateway.stop()


# --- the socket, its folder and its lifetime ------------------------------------------------


def test_folder_and_socket_are_private_and_removed(gw: _Env, runtime: Path) -> None:
    # Covers: NFR-SEC-006
    path = gw.gateway.path
    assert path == runtime / "projectfence" / SESSION / "gw.sock"
    assert stat.S_ISSOCK(path.lstat().st_mode)
    assert stat.S_IMODE(path.lstat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    gw.gateway.stop()
    gw.gateway.stop()  # safe to repeat
    assert not path.parent.exists()


def test_the_tracker_tears_the_gateway_down(environ: dict[str, str], upstream: _Upstream) -> None:
    # Covers: FR-NET-008 (part)
    tracker = Tracker()
    gateway = Gateway.start(
        environ,
        SESSION,
        Allowlist(),
        lambda *a, **k: None,
        resolver=_resolver,
        connector=upstream.connect,
        limits=FAST,
        tracker=tracker,
    )
    assert tracker.pending() == [f"gateway {gateway.path}"]
    assert tracker.teardown() == []
    assert not gateway.path.exists()


def test_an_over_long_path_is_refused_before_anything_is_created(tmp_path: Path) -> None:
    # Covers: FR-NET-008
    deep = tmp_path / ("d" * 100)
    deep.mkdir(mode=0o700)
    environ = {"XDG_RUNTIME_DIR": str(deep)}
    with pytest.raises(ProjectFenceError) as caught:
        socket_path(environ, SESSION)
    assert caught.value.category is Category.ENVIRONMENT
    assert "107 bytes" in caught.value.message
    assert list(deep.iterdir()) == []


@pytest.mark.parametrize("case", ["unset", "relative", "missing", "shared", "file"])
def test_an_unusable_runtime_folder_is_exit_5(tmp_path: Path, case: str) -> None:
    # Covers: FR-NET-008, NFR-SEC-006
    run = tmp_path / "run"
    value = {"unset": "", "relative": "run", "missing": str(run)}.get(case, str(run))
    if case == "shared":
        run.mkdir(mode=0o755)
        run.chmod(0o755)
    elif case == "file":
        run.write_text("x")
    with pytest.raises(ProjectFenceError) as caught:
        socket_path({"XDG_RUNTIME_DIR": value} if value else {}, SESSION)
    assert caught.value.category is Category.ENVIRONMENT


def test_a_runtime_folder_owned_by_someone_else_is_refused(
    runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-006
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    with pytest.raises(ProjectFenceError):
        socket_path({"XDG_RUNTIME_DIR": str(runtime)}, SESSION)
