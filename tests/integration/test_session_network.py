"""T3.4: the gateway's lifecycle in a session, with a fake sandbox, and the blocked summary."""

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.audit import AuditLog
from projectfence.cli.network_output import blocked_count, blocked_hosts
from projectfence.errors import Category, ProjectFenceError
from projectfence.gateway import server
from projectfence.gateway.server import Gateway
from projectfence.sessions import network
from projectfence.sessions.network import Blocked, summarize
from projectfence.system.tracker import Tracker

SESSION = "net123"
RLO = chr(0x202E)


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    return {"XDG_RUNTIME_DIR": str(run), "XDG_STATE_HOME": str(tmp_path / "state")}


@pytest.fixture
def log(environ: dict[str, str]) -> Iterator[AuditLog]:
    audit = AuditLog.open(SESSION, environ)
    yield audit
    audit.close()


def _session_dir(environ: dict[str, str]) -> Path:
    return Path(environ["XDG_RUNTIME_DIR"]) / "projectfence" / SESSION


class _FakeSandbox:
    """Registers like the real sandbox will (T4.1): after the gateway, so it is undone first."""

    def __init__(self, tracker: Tracker, gateway_path: Path) -> None:
        self.started = False
        self.gateway_up_at_teardown: bool | None = None
        self._path = gateway_path
        tracker.register("sandbox", self._undo)

    def start(self) -> None:
        self.started = True

    def _undo(self) -> None:
        self.gateway_up_at_teardown = self._path.exists()


def _ask(path: Path, request: bytes) -> bytes:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(path))
        sock.sendall(request)
        return sock.recv(4096)


# Covers: FR-NET-008, NFR-SEC-003 (part)
@pytest.mark.parametrize("end", ["normal", "crash"])
def test_gateway_first_torn_down_after_the_sandbox_nothing_left(
    environ: dict[str, str], log: AuditLog, end: str
) -> None:
    tracker = Tracker()
    gateway = network.start(environ, SESSION, [], log.write, tracker=tracker)
    assert gateway.path.exists()  # listening before the sandbox is even made
    sandbox = _FakeSandbox(tracker, gateway.path)
    try:
        sandbox.start()
        if end == "crash":
            raise RuntimeError("the sandbox died")
    except RuntimeError:
        pass
    assert tracker.teardown() == []
    assert sandbox.gateway_up_at_teardown is True  # the sandbox went first
    assert not _session_dir(environ).exists()
    assert not any(t.name == "gateway" for t in threading.enumerate())


# Covers: FR-NET-008, NFR-SEC-003 (part)
@pytest.mark.parametrize("kind", ["folder", "file"])
def test_a_gateway_that_cannot_listen_is_exit_6_and_no_sandbox(
    environ: dict[str, str], log: AuditLog, kind: str
) -> None:
    folder = _session_dir(environ)
    folder.mkdir(parents=True, mode=0o700)
    if kind == "folder":  # something where the socket must go: bind fails
        (folder / "gw.sock").mkdir()
    else:
        (folder / "gw.sock").write_text("not ours")
    tracker = Tracker()
    sandbox_started = False
    with pytest.raises(ProjectFenceError) as caught:
        network.start(environ, SESSION, [], log.write, tracker=tracker)
        sandbox_started = True
    assert caught.value.category is Category.SANDBOX
    assert not sandbox_started
    # Not ours: left in place, and the gateway stays tracked so the teardown names it (exit 8).
    assert (folder / "gw.sock").exists()  # never removed: only a socket is (M3 review)
    assert [left.name for left in tracker.teardown()] == [f"gateway {folder / 'gw.sock'}"]


# Covers: FR-NET-008, NFR-SEC-003 (part)
def test_a_gateway_that_is_not_ready_in_time_is_exit_6(
    environ: dict[str, str], log: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "READY_TIMEOUT", 0.05)
    monkeypatch.setattr(Gateway, "_run", lambda self, ready: time.sleep(0.5))
    tracker = Tracker()
    with pytest.raises(ProjectFenceError) as caught:
        network.start(environ, SESSION, [], log.write, tracker=tracker)
    assert caught.value.category is Category.SANDBOX
    assert tracker.pending() == []
    assert not _session_dir(environ).exists()


# Covers: FR-NET-008 (helper)
def test_a_gateway_that_cannot_be_stopped_is_a_named_leftover(
    environ: dict[str, str], log: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_stop = Gateway.stop

    def hung(self: Gateway) -> None:
        raise OSError("the gateway thread did not stop")

    monkeypatch.setattr(Gateway, "stop", hung)  # before start: the tracker keeps this method
    tracker = Tracker()
    gateway = network.start(environ, SESSION, [], log.write, tracker=tracker)
    leftovers = tracker.teardown()
    assert [left.name for left in leftovers] == [f"gateway {gateway.path}"]
    real_stop(gateway)


# Covers: FR-NET-007
def test_blocked_attempts_are_counted_by_host(environ: dict[str, str], log: AuditLog) -> None:
    tracker = Tracker()
    gateway = network.start(environ, SESSION, [], log.write, tracker=tracker)
    try:
        for target in (b"github.com", b"GitHub.com."):  # counted under the checked name
            assert _ask(gateway.path, b"CONNECT " + target + b":443 HTTP/1.1\r\n\r\n").startswith(
                b"HTTP/1.1 403"
            )
        _ask(gateway.path, b"CONNECT 10.0.0.1:443 HTTP/1.1\r\n\r\n")
        _ask(gateway.path, b"nonsense\r\n\r\n")
        bad = f"evil{RLO}.example:443".encode()
        _ask(gateway.path, b"CONNECT " + bad + b" HTTP/1.1\r\n\r\n")
        counts = gateway.blocked()
    finally:
        tracker.teardown()
    raw = f"evil{RLO}.example".encode().decode("latin-1")  # the gateway reads bytes as latin-1
    assert counts == {"github.com": 2, "10.0.0.1": 1, "": 1, raw: 1}
    blocked = summarize(counts)
    assert blocked_count(blocked) == "5 network attempts blocked"
    line = blocked_hosts(blocked)
    assert line is not None
    assert line.startswith("blocked: github.com (2), (bad request) (1), 10.0.0.1 (1), evil")
    assert all(ch not in line for ch in (RLO, "\x80"))


# Covers: FR-NET-007
def test_summary_keeps_five_hosts_most_blocked_first() -> None:
    counts = {"a.org": 1, "b.org": 4, "c.org": 2, "d.org": 2, "e.org": 1, "f.org": 3, "g.org": 1}
    blocked = summarize(counts)
    assert blocked == Blocked(
        14, (("b.org", 4), ("f.org", 3), ("c.org", 2), ("d.org", 2), ("a.org", 1)), 2
    )
    assert blocked_hosts(blocked) == (
        "blocked: b.org (4), f.org (3), c.org (2), d.org (2), a.org (1), +2 more"
    )


# Covers: FR-NET-007
def test_summary_wording_for_none_and_one() -> None:
    assert blocked_count(summarize({})) == "0 network attempts blocked"
    assert blocked_hosts(summarize({})) is None
    assert blocked_count(summarize({"x.org": 1})) == "1 network attempt blocked"


# Covers: FR-NET-007, TH-09 (helper)
def test_distinct_hosts_are_capped_and_the_rest_counted_together(
    environ: dict[str, str], log: AuditLog, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "MAX_BLOCKED_HOSTS", 2)
    tracker = Tracker()
    gateway = network.start(environ, SESSION, [], log.write, tracker=tracker)
    try:
        for host in (b"a.org", b"b.org", b"c.org", b"d.org", b"a.org"):
            _ask(gateway.path, b"CONNECT " + host + b":443 HTTP/1.1\r\n\r\n")
        counts, other = gateway.blocked(), gateway.blocked_other()
    finally:
        tracker.teardown()
    assert counts == {"a.org": 2, "b.org": 1}  # a known host is still counted past the limit
    assert other == 2
    blocked = summarize(counts, other)
    assert blocked_count(blocked) == "5 network attempts blocked"
    assert blocked_hosts(blocked) == "blocked: a.org (2), b.org (1), (other hosts) (2)"


# Covers: FR-NET-008 (helper)
@pytest.mark.parametrize("session", ["../x12", "ab/cde", "ABCDEF", "abc"])
def test_a_bad_session_id_never_becomes_a_path(environ: dict[str, str], session: str) -> None:
    with pytest.raises(ValueError):
        server.socket_path(environ, session)
