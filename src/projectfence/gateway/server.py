"""The gateway: a CONNECT-only forward proxy on a Unix socket (ARCHITECTURE § 6, ADR-0011, T3.2).

- **Where:** ``$XDG_RUNTIME_DIR/projectfence/<session-id>/gw.sock``. ``XDG_RUNTIME_DIR`` must be an
  absolute, user-owned folder that no one else can enter; otherwise the session does not start
  (exit 5, no fallback; owner decision 2026-12-07). The socket path must fit in 107 bytes (the
  108-byte ``sun_path`` with its final NUL), checked before anything is created. The session
  folder is 0700, the socket 0600.
- **What:** only ``CONNECT host:port``. The decision is T3.1's ``decide``, run with a 5 s
  deadline. A block answers 403 and the session goes on (FR-NET-006). An allowed tunnel connects
  only to the checked addresses, in order, 10 s each, and pipes bytes until both sides finish or
  no byte moves either way for 10 minutes.
- **Limits** (owner decisions 2026-12-07): the request head within 10 s (else 408) and at most
  8 KiB (else 431); at most 64 tunnels (else 503).
- **Audit** (FR-NET-005, SESSION_SPEC § 6.2): ``net.allow`` when a tunnel is allowed,
  ``net.closed`` with byte counts when it ends, ``net.block`` with a reason. Never contents.
  Host text that is not a valid name is escaped and cut to 255 characters. If the audit write for
  an allowed tunnel fails, the tunnel is refused: no unlogged traffic.
- **Forbidden attempts** (D70, FR-NET-009): ``on_forbidden`` is called, after the log entry, for
  each attempt to reach something that is not allowed. It is not called for a technical failure
  (an allowed name that does not resolve, too many tunnels, a request that never arrives), nor for
  the hosts Claude Code itself tries (``EXPECTED``), which are blocked all the same.
- **Lifetime:** ``Gateway.start`` registers its teardown with the tracker before it creates the
  folder (golden rule 7), runs the server in its own thread, and returns once it listens, or
  raises exit 5 (FR-NET-008). ``stop`` is safe to repeat.

The resolver, the upstream connector and the audit writer are parameters, so tests need no
network.
"""

import asyncio
import collections
import concurrent.futures
import contextlib
import errno
import os
import re
import stat
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.gateway.decide import Allowlist, Decision, Reason, Resolver, decide
from projectfence.gateway.decide import system_resolver as default_resolver
from projectfence.system.files import private_dir
from projectfence.system.text import escape_untrusted
from projectfence.system.tracker import TRACKER, Tracker

APP = "projectfence"
SOCKET_NAME = "gw.sock"
MAX_SOCKET_PATH = 107  # bytes: sun_path is 108, with the final NUL
MAX_HOST_TEXT = 255
MAX_BLOCKED_HOSTS = 1000  # distinct hosts counted one by one; later new ones go to blocked_other
_SESSION_ID = re.compile(r"[a-z0-9]{6}")  # as the audit log (T1.8)
READY_TIMEOUT = 10.0  # seconds for the gateway to listen before the session gives up (T3.4)

type Streams = tuple[asyncio.StreamReader, asyncio.StreamWriter]
type Connector = Callable[[str, int], Awaitable[Streams]]
type Audit = Callable[..., None]  # AuditLog.write(event, **fields)
type OnForbidden = Callable[[str, int], None]  # the host (raw, as in ``blocked``) and the port

# Claude Code tries these itself (ADR-0011): blocked, but no sign of a hostile agent. Exact names.
EXPECTED = frozenset({"mcp-proxy.anthropic.com", "downloads.claude.ai"})

_REASONS = {  # SESSION_SPEC § 6.2
    Reason.PORT: "port",
    Reason.BAD_NAME: "bad_name",
    Reason.IP_LITERAL: "ip_literal",
    Reason.NOT_LISTED: "not_allowed",
    Reason.UNRESOLVED: "unresolved",
    Reason.NOT_PUBLIC: "private_address",
}
_VERSIONS = frozenset({b"HTTP/1.1", b"HTTP/1.0"})
_CHUNK = 64 * 1024


@dataclass(frozen=True)
class Limits:
    head_timeout: float = 10
    head_bytes: int = 8 * 1024
    dns_timeout: float = 5
    connect_timeout: float = 10
    idle_timeout: float = 600
    max_tunnels: int = 64


def _environment_error(message: str, fix: str) -> ProjectFenceError:
    return ProjectFenceError(message, fix, Category.ENVIRONMENT)


def socket_path(environ: Mapping[str, str], session: str) -> Path:
    """The socket's path for ``session``, after checking ``XDG_RUNTIME_DIR``. Creates nothing."""
    if not _SESSION_ID.fullmatch(session):
        raise ValueError("a session ID is six lowercase letters and digits")
    value = environ.get("XDG_RUNTIME_DIR", "")
    fix = "start ProjectFence from a normal login session, which sets XDG_RUNTIME_DIR"
    if not os.path.isabs(value):
        raise _environment_error("XDG_RUNTIME_DIR is not set to an absolute folder", fix)
    try:
        info = os.lstat(value)
    except OSError:
        raise _environment_error("XDG_RUNTIME_DIR does not exist", fix) from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise _environment_error("XDG_RUNTIME_DIR is not a private folder of yours (0700)", fix)
    path = Path(value) / APP / session / SOCKET_NAME
    if len(os.fsencode(path)) > MAX_SOCKET_PATH:
        raise _environment_error(
            "the gateway socket path is longer than 107 bytes",
            "set XDG_RUNTIME_DIR to a shorter folder, such as /run/user/<uid>",
        )
    return path


def remove_leftover(environ: Mapping[str, str], session: str) -> None:
    """Remove the socket and folder of a session whose ProjectFence was killed (T4.8). Missing is
    fine. No link is followed, and only a socket is deleted: anything else raises ``OSError``."""
    if not _SESSION_ID.fullmatch(session):
        raise ValueError("a session ID is six lowercase letters and digits")
    runtime = environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        return  # without it no gateway could start
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    with contextlib.suppress(FileNotFoundError):
        parent = os.open(Path(runtime) / APP, flags)
        try:
            folder = os.open(session, flags, dir_fd=parent)
            try:
                with contextlib.suppress(FileNotFoundError):
                    info = os.stat(SOCKET_NAME, dir_fd=folder, follow_symlinks=False)
                    if stat.S_ISSOCK(info.st_mode):
                        os.unlink(SOCKET_NAME, dir_fd=folder)
            finally:
                os.close(folder)
            os.rmdir(session, dir_fd=parent)
        finally:
            os.close(parent)


async def open_tcp(host: str, port: int) -> Streams:
    return await asyncio.open_connection(host, port)


def _response(code: int, text: str) -> bytes:
    return f"HTTP/1.1 {code} {text}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()


class _Refused(Exception):
    def __init__(self, code: int, text: str) -> None:
        self.code = code
        self.text = text


def _parse_head(head: bytes) -> tuple[str, int]:
    """``(host text, port)`` of a ``CONNECT host:port HTTP/1.x`` head. Raises ``_Refused``."""
    line = head.split(b"\r\n", 1)[0]
    parts = line.split(b" ")
    if len(parts) != 3 or parts[2] not in _VERSIONS:
        raise _Refused(400, "Bad Request")
    method, target, _ = parts
    if method != b"CONNECT":
        raise _Refused(403, "Forbidden")  # plain HTTP is refused
    host, sep, port = target.rpartition(b":")
    if not sep or not port.isdigit() or len(port) > 5 or not 0 < int(port) < 65536:
        raise _Refused(400, "Bad Request")
    return host.decode("latin-1"), int(port)


class Gateway:
    """A running gateway. Use ``Gateway.start``; ``stop`` it when the session ends."""

    def __init__(
        self,
        path: Path,
        allowlist: Allowlist,
        audit: Audit,
        resolver: Resolver,
        connector: Connector,
        limits: Limits,
        on_forbidden: OnForbidden | None = None,
    ) -> None:
        self.path = path
        self._allowlist = allowlist
        self._audit = audit
        self._resolver = resolver
        self._connector = connector
        self._limits = limits
        self._on_forbidden = on_forbidden
        self._executor = concurrent.futures.ThreadPoolExecutor(thread_name_prefix="gw-dns")
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stopping: asyncio.Event | None = None
        self._error: BaseException | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._tunnels = 0
        self._stop_lock = threading.Lock()
        self._blocked: collections.Counter[str] = collections.Counter()
        self._blocked_other = 0
        self._blocked_lock = threading.Lock()

    @classmethod
    def start(
        cls,
        environ: Mapping[str, str],
        session: str,
        allowlist: Allowlist,
        audit: Audit,
        *,
        resolver: Resolver = default_resolver,
        connector: Connector = open_tcp,
        limits: Limits | None = None,
        on_forbidden: OnForbidden | None = None,
        tracker: Tracker = TRACKER,
    ) -> "Gateway":
        path = socket_path(environ, session)
        gateway = cls(path, allowlist, audit, resolver, connector, limits or Limits(), on_forbidden)
        handle = tracker.register(f"gateway {path}", gateway.stop)
        try:
            with private_dir(path.parent.parent.parent, APP, session):
                pass
            ready = threading.Event()
            gateway._thread = threading.Thread(
                target=gateway._run, args=(ready,), name="gateway", daemon=True
            )
            gateway._thread.start()
            if not ready.wait(READY_TIMEOUT) or gateway._error is not None:
                raise ProjectFenceError(
                    "the network gateway could not start",
                    "check XDG_RUNTIME_DIR; remove a leftover gw.sock of a crashed session",
                    Category.SANDBOX,
                ) from None
        except BaseException:
            # A stop that fails here must not hide the start error; the gateway stays tracked
            # and is reported as left over (exit 8) by the teardown.
            with contextlib.suppress(Exception):
                gateway.stop()
                handle.release()
            raise
        return gateway

    # --- the event loop thread ---------------------------------------------------------------

    def _run(self, ready: threading.Event) -> None:
        asyncio.run(self._main(ready))

    async def _main(self, ready: threading.Event) -> None:
        self._loop = asyncio.get_running_loop()
        self._stopping = asyncio.Event()
        try:
            server = await asyncio.start_unix_server(
                self._handle, path=os.fspath(self.path), limit=self._limits.head_bytes
            )
            os.chmod(self.path, 0o600)
        except BaseException as exc:  # reported by start(); the message is not shown
            self._error = exc
            ready.set()
            return
        ready.set()
        await self._stopping.wait()
        server.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        try:
            await self._serve(reader, writer)
        except (OSError, asyncio.IncompleteReadError):
            pass  # the client went away
        finally:
            if task is not None:
                self._tasks.discard(task)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    def blocked(self) -> dict[str, int]:
        """Blocked attempts so far, by host: the checked name, else the raw text (unescaped, cut to
        255 characters; escape it before showing it). "" means a request without a host."""
        with self._blocked_lock:
            return dict(self._blocked)

    def blocked_other(self) -> int:
        """Blocked attempts to hosts beyond the first ``MAX_BLOCKED_HOSTS`` distinct ones (memory
        stays bounded however many names the agent makes up; M3 review, owner decision)."""
        with self._blocked_lock:
            return self._blocked_other

    def _block(
        self,
        host_text: str,
        port: int,
        reason: str,
        decision: Decision | None,
        *,
        technical: bool = False,
    ) -> None:
        name = decision.host if decision is not None and decision.host else host_text
        key = name = name[:MAX_HOST_TEXT]
        with self._blocked_lock:
            if key in self._blocked or len(self._blocked) < MAX_BLOCKED_HOSTS:
                self._blocked[key] += 1
            else:
                self._blocked_other += 1
        if decision is not None and decision.host:
            fields: dict[str, object] = {"host": decision.host}
        else:
            text = escape_untrusted(host_text)[:MAX_HOST_TEXT]
            key = "ip" if reason == "ip_literal" else "host"
            fields = {key: text}
        with contextlib.suppress(Exception):  # a failed block log never lets traffic through
            self._audit("net.block", port=port, reason=reason, **fields)
        expected = reason == "not_allowed" and name in EXPECTED
        if self._on_forbidden is not None and not technical and not expected:
            self._on_forbidden(name, port)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        limits = self._limits
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), limits.head_timeout)
        except TimeoutError:
            self._block("", 0, "bad_request", None, technical=True)
            writer.write(_response(408, "Request Timeout"))
            return
        except (asyncio.LimitOverrunError, ValueError):
            self._block("", 0, "bad_request", None)
            writer.write(_response(431, "Request Header Fields Too Large"))
            return
        try:
            host_text, port = _parse_head(head)
        except _Refused as refused:
            self._block("", 0, "bad_request", None)
            writer.write(_response(refused.code, refused.text))
            return
        decision = await self._decide(host_text, port)
        if decision.reason is not None:
            technical = decision.reason is Reason.UNRESOLVED
            self._block(host_text, port, _REASONS[decision.reason], decision, technical=technical)
            writer.write(_response(403, "Forbidden"))
            return
        if self._tunnels >= limits.max_tunnels:
            self._block(host_text, port, "too_many", decision, technical=True)
            writer.write(_response(503, "Service Unavailable"))
            return
        try:
            self._audit("net.allow", host=decision.host, port=port)
        except Exception:
            writer.write(_response(500, "Internal Server Error"))  # no unlogged traffic
            return
        self._tunnels += 1
        try:
            await self._tunnel(decision, reader, writer)
        finally:
            self._tunnels -= 1

    async def _decide(self, host_text: str, port: int) -> Decision:
        call = asyncio.get_running_loop().run_in_executor(
            self._executor, decide, host_text, port, self._allowlist, self._resolver
        )
        try:
            return await asyncio.wait_for(call, self._limits.dns_timeout)
        except TimeoutError:
            return Decision("", port, Reason.UNRESOLVED)

    async def _connect(self, decision: Decision) -> Streams | None:
        for address in decision.addresses:
            try:
                return await asyncio.wait_for(
                    self._connector(str(address), decision.port), self._limits.connect_timeout
                )
            except (OSError, TimeoutError):
                continue
        return None

    async def _tunnel(
        self, decision: Decision, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        started = time.monotonic()
        counts = {"up": 0, "down": 0}
        upstream = await self._connect(decision)
        try:
            if upstream is None:
                writer.write(_response(502, "Bad Gateway"))
                return
            up_reader, up_writer = upstream
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            last = [time.monotonic()]
            try:
                await asyncio.gather(
                    self._pipe(reader, up_writer, counts, "up", last),
                    self._pipe(up_reader, writer, counts, "down", last),
                )
            finally:
                up_writer.close()
                with contextlib.suppress(Exception):
                    await up_writer.wait_closed()
        finally:
            with contextlib.suppress(Exception):
                self._audit(
                    "net.closed",
                    host=decision.host,
                    port=decision.port,
                    bytes_up=counts["up"],
                    bytes_down=counts["down"],
                    seconds=round(time.monotonic() - started, 3),
                )

    async def _pipe(
        self,
        source: asyncio.StreamReader,
        sink: asyncio.StreamWriter,
        counts: dict[str, int],
        key: str,
        last: list[float],
    ) -> None:
        idle = self._limits.idle_timeout
        try:
            while True:
                left = idle - (time.monotonic() - last[0])
                if left <= 0:
                    break
                try:
                    data = await asyncio.wait_for(source.read(_CHUNK), left)
                except TimeoutError:
                    continue  # the other direction may have moved bytes meanwhile
                if not data:
                    if sink.can_write_eof():
                        sink.write_eof()
                    return
                last[0] = time.monotonic()
                counts[key] += len(data)
                sink.write(data)
                await sink.drain()
        except (OSError, asyncio.IncompleteReadError):
            pass
        sink.close()  # idle or broken: end both directions

    # --- stopping ------------------------------------------------------------------------------

    def stop(self) -> None:
        """Stop serving, end every tunnel, remove the socket and its folder. Safe to repeat."""
        with self._stop_lock:
            loop, stopping, thread = self._loop, self._stopping, self._thread
            if loop is not None and stopping is not None and thread is not None:
                with contextlib.suppress(RuntimeError):  # the loop already ended
                    loop.call_soon_threadsafe(stopping.set)
                thread.join(timeout=10)
                if thread.is_alive():
                    raise OSError(errno.EBUSY, "the gateway thread did not stop")
            self._executor.shutdown(wait=False, cancel_futures=True)
            with contextlib.suppress(FileNotFoundError):
                if stat.S_ISSOCK(os.lstat(self.path).st_mode):  # only a socket, never a folder
                    os.unlink(self.path)
            with contextlib.suppress(FileNotFoundError):
                os.rmdir(self.path.parent)
