"""T3.3: the relay, on the host, between a loopback listener and a Unix socket. The pod wiring
itself is proven by the owner-run spike (T3.3)."""

import ast
import asyncio
import contextlib
import socket
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from projectfence.audit import AuditLog
from projectfence.gateway import Allowlist, relay
from projectfence.gateway.server import Gateway, Limits, Streams
from projectfence.system.tracker import Tracker
from support.sockets import stop_listener

RELAY_FILE = Path(relay.__file__)
_SERVERS: list[socket.socket] = []


@pytest.fixture(autouse=True)
def _stop_servers() -> Iterator[None]:
    yield
    while _SERVERS:
        stop_listener(_SERVERS.pop())


class _UnixServer:
    """A stand-in gateway: answers each connection with ``handler``."""

    def __init__(self, path: Path, handler: Callable[[socket.socket], None]) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(str(path))
        self.sock.listen(16)
        self.handler = handler
        _SERVERS.append(self.sock)
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            self.handler(conn)


def _upper_after_eof(conn: socket.socket) -> None:
    """Reads everything until the half-close, then answers in upper case."""
    data = b""
    while chunk := conn.recv(65536):
        data += chunk
    conn.sendall(data.upper())


def _start_relay(path: Path, limit: int = relay.MAX_CONNECTIONS) -> tuple[socket.socket, int]:
    listener = relay.listen(port=0)

    def run() -> None:
        with contextlib.suppress(OSError):  # the test closed the listener
            relay.serve(listener, str(path), limit)

    threading.Thread(target=run, daemon=True).start()
    return listener, listener.getsockname()[1]


@pytest.fixture
def sock_path(tmp_path: Path) -> Path:
    return tmp_path / "gw.sock"


@pytest.fixture
def relay_port(sock_path: Path) -> Iterator[int]:
    listener, port = _start_relay(sock_path)
    yield port
    stop_listener(listener)


def _client(port: int) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    return sock


def _read_all(sock: socket.socket) -> bytes:
    data = b""
    while chunk := sock.recv(65536):
        data += chunk
    return data


# Covers: FR-NET-001 (part)
def test_forwards_both_ways_and_passes_the_half_close(sock_path: Path, relay_port: int) -> None:
    _UnixServer(sock_path, _upper_after_eof)
    big = b"x" * 300_000
    with _client(relay_port) as sock:
        sock.sendall(b"hello " + big)
        sock.shutdown(socket.SHUT_WR)
        assert _read_all(sock) == b"HELLO " + big.upper()


# Covers: FR-NET-004 (part)
def test_listens_on_loopback_only_and_on_the_fixed_port() -> None:
    assert (relay.HOST, relay.PORT) == ("127.0.0.1", 18080)
    with relay.listen(port=0) as listener:
        assert listener.getsockname()[0] == "127.0.0.1"


# Covers: FR-NET-001 (part)
def test_no_gateway_closes_the_client_and_the_relay_keeps_serving(
    sock_path: Path, relay_port: int
) -> None:
    with _client(relay_port) as sock:
        assert sock.recv(10) == b""
    _UnixServer(sock_path, _upper_after_eof)
    with _client(relay_port) as sock:
        sock.sendall(b"again")
        sock.shutdown(socket.SHUT_WR)
        assert _read_all(sock) == b"AGAIN"


# Covers: FR-NET-001 (part)
def test_over_the_limit_a_new_connection_is_closed(sock_path: Path) -> None:
    release = threading.Event()

    def hold(conn: socket.socket) -> None:
        conn.sendall(b"held")
        release.wait(5)

    _UnixServer(sock_path, hold)
    listener, port = _start_relay(sock_path, limit=1)
    try:
        first = _client(port)
        assert first.recv(4) == b"held"
        with _client(port) as second:
            assert second.recv(10) == b""
        release.set()
        assert first.recv(10) == b""
        first.close()
        for _ in range(50):  # the slot is freed once the first pair has ended
            with _client(port) as third:
                data = third.recv(4)
            if data == b"held":
                break
        assert data == b"held"
    finally:
        release.set()
        stop_listener(listener)


# Covers: FR-NET-001 (part)
def test_through_the_real_gateway(tmp_path: Path) -> None:
    runtime = tmp_path / "run"
    runtime.mkdir(mode=0o700)
    environ = {"XDG_RUNTIME_DIR": str(runtime), "XDG_STATE_HOME": str(tmp_path / "state")}
    echo = socket.create_server(("127.0.0.1", 0))

    def serve_echo() -> None:
        conn, _ = echo.accept()
        with conn:
            while data := conn.recv(65536):
                conn.sendall(data)

    threading.Thread(target=serve_echo, daemon=True).start()

    async def connect(host: str, port: int) -> Streams:
        return await asyncio.open_connection("127.0.0.1", echo.getsockname()[1])

    log = AuditLog.open("relay1", environ)
    gateway = Gateway.start(
        environ,
        "relay1",
        Allowlist(["pypi.org"]),
        log.write,
        resolver=lambda host: ["151.101.0.223"],
        connector=connect,
        limits=Limits(head_timeout=1, dns_timeout=1, connect_timeout=1, idle_timeout=2),
        tracker=Tracker(),
    )
    listener, port = _start_relay(gateway.path)
    try:
        with _client(port) as sock:
            sock.sendall(b"CONNECT pypi.org:443 HTTP/1.1\r\nHost: pypi.org:443\r\n\r\n")
            head = b""
            while b"\r\n\r\n" not in head:
                head += sock.recv(4096)
            assert head.startswith(b"HTTP/1.1 200")
            sock.sendall(b"ping")
            assert sock.recv(4) == b"ping"
        with _client(port) as sock:
            sock.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
            assert sock.recv(4096).startswith(b"HTTP/1.1 403")
    finally:
        stop_listener(listener)
        gateway.stop()
        log.close()
        stop_listener(echo)


# Covers: FR-NET-001 (part)
def test_relay_is_standalone() -> None:
    """It runs in a container without ProjectFence installed: standard library only."""
    tree = ast.parse(RELAY_FILE.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    assert names == {"contextlib", "socket", "sys", "threading"}


# Covers: FR-NET-001 (helper)
def test_usage_error() -> None:
    assert relay.main([]) == 2
