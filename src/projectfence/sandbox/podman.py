"""The Podman runtime (ARCHITECTURE § 5 and § 6, ADR-0010, ADR-0011; T4.1).

Start order (T4.5 decision 7, replacing T3.3 decision 8): the relay container runs first with
``--network=none``, gets the gateway folder (ro) and ``gateway/relay.py`` (ro), and prints
``relay: ready``; the agent's container is then created in the relay's network and user
namespaces, and starts only through ``podman start --attach``, with the terminal attached.
The agent gets an empty read-only ``/sys`` (T4.5 decision 8), or it would see the host's network
interfaces. (The old order, agent first and relay joining it, started the agent early:
``podman run --network=container:<x>`` starts ``<x>``.) Teardown removes the agent first:
Podman keeps a container whose network another one uses (T3.5).

Rules kept here:
- Every container is registered with the tracker *before* it is created, and carries the label
  ``projectfence.session=<id>``; only labelled containers with our names are ever touched.
- Every ``podman`` call runs with the session folder as its current folder (FR-SBX-013, TH-25).
- The environment is only what ``environment()`` lists (FR-SBX-008, FR-SBX-012). A secret is
  passed by name (``--env NAME``) from Podman's own environment, never in the argument list.
- Mount sources are checked without following links. A read-only symlink is not mounted (owner
  decision 2026-12-14); any other link stops the session. Mount values are CSV-quoted.
- Any failure before the agent starts is a ``ProjectFenceError``: no sandbox (fail closed).
"""

import contextlib
import json
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.gateway import relay
from projectfence.policy.loader import Limits
from projectfence.system.run import Attached, Result, run, run_attached
from projectfence.system.text import escape_untrusted
from projectfence.system.tracker import TRACKER, Handle, Tracker

DEFAULT_IMAGE = "localhost/projectfence/default:latest"
LABEL = "projectfence.session"
PREFIX = "projectfence-"
RELAY_SUFFIX = "-relay"
SESSION_ID = re.compile(r"[a-z0-9]{6}")
TERM_NAME = re.compile(r"[A-Za-z0-9._+-]{1,64}")
DEFAULT_TERM = "xterm-256color"
PROXY_URL = f"http://127.0.0.1:{relay.PORT}"
RELAY_FILE = Path(relay.__file__)
# Podman copies the host's /etc/hosts (its name and private names) into a container that has none
# of its own, so both containers get this one, with only localhost (M4 review, TH-01).
HOSTS_FILE = Path(__file__).parent / "hosts"
# Without this, Ctrl+P Ctrl+Q would detach the terminal and end the session, and Podman would hold
# back every Ctrl+P, a key Claude Code uses (M4 review).
NO_DETACH = "--detach-keys="
RELAY_LIMITS = ("--memory=256m", "--memory-swap=256m", "--cpus=0.5", "--pids-limit=64")
READY_LINE = b"relay: ready"
READY_SECONDS = 10.0
PODMAN_SECONDS = 60.0
POLL_SECONDS = 0.1  # how often ``wait_or_end`` looks whether the agent has exited
KILLED_SECONDS = 10.0  # for the terminal client to end after its container was killed
WAIT_SECONDS = 30.0  # for Podman to record an exit that already happened

# Paths inside the containers.
WORKSPACE = "/workspace"
CONFIG = "/pf/claude"
BINARY = "/pf/bin/claude"
GATEWAY = "/pf/gw"
RELAY_SCRIPT = "/pf/relay.py"

# What rootless Podman itself needs from the real environment. Never passed into a container:
# the container's environment is built from ``environment()`` alone.
PODMAN_ENV_KEYS = ("HOME", "USER", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME")


@dataclass(frozen=True)
class Spec:
    """What one sandbox gets. Paths are host paths. ``read_only`` are workspace-relative files
    ("/"-separated, as the copy plan gives them). ``credentials`` is ``None`` with an API key."""

    session_id: str
    session_dir: Path
    read_only: tuple[str, ...]
    claude_config: Path
    credentials: Path | None
    claude_binary: Path
    gateway_dir: Path
    limits: Limits
    image: str | None  # the policy's ``sandbox.image``; ``None`` is ProjectFence's default
    term: str | None = None
    api_key: str | None = field(default=None, repr=False)
    tty: bool = True

    def __post_init__(self) -> None:
        if not SESSION_ID.fullmatch(self.session_id):
            raise ValueError("not a session ID")

    @property
    def workspace(self) -> Path:
        return self.session_dir / "workspace"

    @property
    def agent_image(self) -> str:
        return self.image or DEFAULT_IMAGE


def agent_name(session_id: str) -> str:
    return f"{PREFIX}{session_id}"


def relay_name(session_id: str) -> str:
    return f"{PREFIX}{session_id}{RELAY_SUFFIX}"


TAIL_LINES = 10


def output_tail(result: Result, lines: int = TAIL_LINES) -> str:
    """The last lines of a program's output, escaped: they can hold file names (owner decision
    2026-12-14, T4.5)."""
    text = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    return "\n".join(escape_untrusted(line) for line in text.splitlines()[-lines:])


class StartFailed(ProjectFenceError):
    """A podman step failed before the agent started (exit 6). ``tail`` is podman's last lines,
    already escaped; the CLI shows them before the error."""

    def __init__(self, message: str, tail: str) -> None:
        super().__init__(
            message, "run 'projectfence check'; if it keeps happening, report it", Category.SANDBOX
        )
        self.tail = tail


def _sandbox_error(message: str) -> ProjectFenceError:
    return ProjectFenceError(
        message,
        "run 'projectfence check'; if it keeps happening, report it",
        Category.SANDBOX,
    )


def podman_env(environ: Mapping[str, str]) -> dict[str, str]:
    """What the ``podman`` program itself needs from ``environ`` (its storage and runtime)."""
    return {key: environ[key] for key in PODMAN_ENV_KEYS if environ.get(key)}


def environment(spec: Spec) -> tuple[list[str], dict[str, str]]:
    """The container's environment (ARCHITECTURE § 5): the ``--env`` arguments, and what must be
    added to Podman's own environment for a variable passed by name (the API key)."""
    term = spec.term if spec.term and TERM_NAME.fullmatch(spec.term) else DEFAULT_TERM
    values = {
        "HOME": "/tmp",  # noqa: S108 - the container's own private tmpfs
        "TERM": term,
        "CLAUDE_CONFIG_DIR": CONFIG,
        "HTTPS_PROXY": PROXY_URL,
        "HTTP_PROXY": PROXY_URL,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
        # Otherwise every start asks for github.com, which network.on_block would end (D72).
        "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
    }
    args = [f"--env={key}={value}" for key, value in values.items()]
    secret: dict[str, str] = {}
    if spec.api_key is not None:
        args.append("--env=ANTHROPIC_API_KEY")  # the value comes from Podman's environment
        secret["ANTHROPIC_API_KEY"] = spec.api_key
    return args, secret


def _quote(field_text: str) -> str:
    """One CSV field of ``--mount``, always quoted (owner decision 2026-12-14)."""
    if "\0" in field_text:
        raise ValueError("a mount path cannot hold a NUL character")
    return '"' + field_text.replace('"', '""') + '"'


def mount(source: Path | str, destination: str, *, read_only: bool) -> str:
    """A ``--mount`` argument for a bind mount; every value is quoted."""
    fields = ["type=bind", f"source={source}", f"destination={destination}"]
    if read_only:
        fields.append("ro=true")
    return "--mount=" + ",".join(_quote(item) for item in fields)


def hosts_mount() -> str:
    """ProjectFence's own ``/etc/hosts``, read-only, in place of a copy of the host's."""
    return mount(_own(HOSTS_FILE, folder=False), "/etc/hosts", read_only=True)


def _own(path: Path, *, folder: bool) -> Path:
    """``path`` must be absolute and exist as a folder or a regular file, and not be a link."""
    if not path.is_absolute():
        raise _sandbox_error("a sandbox path is not absolute")
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        raise _sandbox_error(f"a file the sandbox needs is missing: {path.name}") from None
    if not (stat.S_ISDIR(mode) if folder else stat.S_ISREG(mode)):
        raise _sandbox_error(f"a file the sandbox needs has the wrong type: {path.name}")
    return path


def _read_only_source(workspace: Path, relpath: str) -> Path | None:
    """The host file to mount over ``relpath``, or ``None`` for a symlink (not mounted). Every
    part is checked without following links; a link before the last part stops the session."""
    parts = relpath.split("/")
    if not relpath or any(part in ("", ".", "..") for part in parts):
        raise _sandbox_error("a read-only path is not a plain relative path")
    current = workspace
    for index, part in enumerate(parts):
        current = current / part
        try:
            mode = os.lstat(current).st_mode
        except OSError:
            raise _sandbox_error("a read-only file is missing from the workspace") from None
        last = index == len(parts) - 1
        if stat.S_ISLNK(mode):
            if last:
                return None
            raise _sandbox_error("a read-only path goes through a link in the workspace")
        if not last and not stat.S_ISDIR(mode):
            raise _sandbox_error("a read-only path goes through a file in the workspace")
        if last and not stat.S_ISREG(mode):
            raise _sandbox_error("a read-only path is not a regular file")
    return current


# An empty read-only /sys for the agent (T4.5 decision 8, T3.3 fix B): a container in another
# container's network namespace otherwise sees the host's /sys (interface names, MAC addresses).
# Podman still mounts the cgroup files at /sys/fs/cgroup, so limits stay readable.
SYS_COVER = "--tmpfs=/sys:ro,size=0"


def _hardening() -> list[str]:
    return [
        f"--user={os.getuid()}:{os.getgid()}",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--pull=never",
        "--http-proxy=false",
    ]


def create_args(spec: Spec) -> tuple[list[str], dict[str, str]]:
    """``podman create`` for the agent's container, and the extra Podman environment."""
    workspace = _own(spec.workspace, folder=True)
    mounts = [mount(workspace, WORKSPACE, read_only=False)]
    for relpath in spec.read_only:
        source = _read_only_source(workspace, relpath)
        if source is not None:
            mounts.append(mount(source, f"{WORKSPACE}/{relpath}", read_only=True))
    mounts.append(mount(_own(spec.claude_config, folder=True), CONFIG, read_only=False))
    if spec.credentials is not None:
        credentials = _own(spec.credentials, folder=False)
        mounts.append(mount(credentials, f"{CONFIG}/.credentials.json", read_only=False))
    mounts.append(mount(_own(spec.claude_binary, folder=False), BINARY, read_only=True))
    mounts.append(hosts_mount())
    env_args, secret = environment(spec)
    limits = spec.limits
    args = [
        "create",
        f"--name={agent_name(spec.session_id)}",
        f"--label={LABEL}={spec.session_id}",
        f"--network=container:{relay_name(spec.session_id)}",
        f"--userns=container:{relay_name(spec.session_id)}",
        *_hardening(),
        "--tmpfs=/tmp",
        SYS_COVER,
        f"--memory={limits.memory_mib}m",
        f"--memory-swap={limits.memory_mib}m",
        f"--cpus={limits.cpus:g}",
        f"--pids-limit={limits.pids}",
        *(["--interactive", "--tty"] if spec.tty else []),
        f"--workdir={WORKSPACE}",
        *env_args,
        *mounts,
        spec.agent_image,
        BINARY,
    ]
    return args, secret


def relay_args(spec: Spec) -> list[str]:
    """``podman run -d`` for the relay container. It owns the network and user namespaces that
    the agent joins (T4.5 decision 7): ``podman run --network=container:<x>`` starts ``<x>``, so
    the agent cannot own them without being started early."""
    gateway_dir = _own(spec.gateway_dir, folder=True)
    return [
        "run",
        "--detach",
        f"--name={relay_name(spec.session_id)}",
        f"--label={LABEL}={spec.session_id}",
        "--network=none",
        "--userns=keep-id",
        *_hardening(),
        *RELAY_LIMITS,
        mount(gateway_dir, GATEWAY, read_only=True),
        mount(_own(RELAY_FILE, folder=False), RELAY_SCRIPT, read_only=True),
        hosts_mount(),
        DEFAULT_IMAGE,
        "python3",
        "-I",
        "-S",
        RELAY_SCRIPT,
        f"{GATEWAY}/gw.sock",
    ]


@dataclass
class Sandbox:
    """A started sandbox: what ``wait`` and ``stop`` need. ``for_session`` rebuilds one from a
    session ID alone, to remove the containers of a stale session (T4.4)."""

    session_id: str
    cwd: Path
    environ: Mapping[str, str]
    attached: Attached | None = None
    tracked: list[Handle] = field(default_factory=list)

    @classmethod
    def for_session(cls, session_id: str, cwd: Path, environ: Mapping[str, str]) -> "Sandbox":
        if not SESSION_ID.fullmatch(session_id):
            raise ValueError("not a session ID")
        return cls(session_id, cwd, environ)

    def podman(self, args: Sequence[str], timeout: float = PODMAN_SECONDS) -> Result:
        return run(["podman", *args], timeout=timeout, env=podman_env(self.environ), cwd=self.cwd)

    def remove(self, name: str) -> None:
        """Remove one container; a missing one is fine. A failure raises (exit 8 via teardown)."""
        result = self.podman(["rm", "--force", "--time=0", "--ignore", name])
        if not result.ok:
            raise ProjectFenceError(
                f"the sandbox container {name} could not be removed",
                f"remove it with 'podman rm -f {name}'",
                Category.CLEANUP,
            )


def _image_present(sandbox: Sandbox, image: str) -> None:
    if sandbox.podman(["image", "exists", image]).ok:
        return
    if image == DEFAULT_IMAGE:
        raise ProjectFenceError(
            "ProjectFence's sandbox image is missing",
            "run 'projectfence update'",
            Category.ENVIRONMENT,
        )
    raise ProjectFenceError(
        f"the sandbox image {image} from the policy is missing",
        "pull or build that image yourself, or remove sandbox.image from the policy",
        Category.ENVIRONMENT,
    )


def _must(
    sandbox: Sandbox, step: str, args: Sequence[str], env: Mapping[str, str] | None = None
) -> None:
    result = run(
        ["podman", *args],
        timeout=PODMAN_SECONDS,
        env={**podman_env(sandbox.environ), **(env or {})},
        cwd=sandbox.cwd,
    )
    if not result.ok:
        raise StartFailed(
            f"the sandbox could not be started (podman {step} failed)", output_tail(result)
        )


def _wait_ready(sandbox: Sandbox, name: str) -> None:
    deadline = time.monotonic() + READY_SECONDS
    while True:
        logs = sandbox.podman(["logs", name], timeout=READY_SECONDS)
        if READY_LINE in logs.stdout:
            return
        if time.monotonic() > deadline:
            raise _sandbox_error(f"the network relay was not ready within {READY_SECONDS:g} s")
        time.sleep(0.1)


def start(
    spec: Spec,
    environ: Mapping[str, str],
    *,
    tracker: Tracker = TRACKER,
    before_attach: Callable[[], None] | None = None,
) -> Sandbox:
    """Start the sandbox with the terminal attached (ARCHITECTURE § 5). The gateway must already
    listen in ``spec.gateway_dir``. Raises ``ProjectFenceError``; then no agent has started.
    ``before_attach`` runs once everything is ready, just before the agent starts (the session
    is marked ``running`` there, T4.5); if it raises, the agent never starts."""
    sandbox = Sandbox(spec.session_id, _own(spec.session_dir, folder=True), environ)
    create, secret = create_args(spec)
    relay_run = relay_args(spec)
    for image in dict.fromkeys((spec.agent_image, DEFAULT_IMAGE)):
        _image_present(sandbox, image)
    agent, relay_container = agent_name(spec.session_id), relay_name(spec.session_id)
    sandbox.tracked.append(
        tracker.register(relay_container, lambda: sandbox.remove(relay_container))
    )
    _must(sandbox, "run (relay)", relay_run)
    _wait_ready(sandbox, relay_container)
    sandbox.tracked.append(tracker.register(agent, lambda: sandbox.remove(agent)))
    _must(sandbox, "create", create, secret)
    if before_attach is not None:
        before_attach()
    sandbox.tracked.append(tracker.register(f"{agent} terminal", lambda: _kill(sandbox)))
    sandbox.attached = run_attached(
        ["podman", "start", "--attach", NO_DETACH, *(["--interactive"] if spec.tty else []), agent],
        env=podman_env(environ),
        cwd=sandbox.cwd,
    )
    return sandbox


def _kill(sandbox: Sandbox) -> None:
    if sandbox.attached is not None:
        sandbox.attached.kill()


def wait(sandbox: Sandbox) -> int:
    """Return Claude Code's exit code when it exits. The code comes from ``podman wait``, which
    blocks until Podman has recorded the exit. The attached client's own code is not reliable
    (T4.1 owner runs 2 and 4, old start order: 0 for an OOM-killed agent), and ``inspect``
    right after the attach can still show the container as running (a race). The client's code
    is used only if ``podman wait`` fails."""
    if sandbox.attached is None:
        raise ValueError("this sandbox was not started")
    attached = sandbox.attached.wait()
    result = sandbox.podman(["wait", agent_name(sandbox.session_id)], timeout=WAIT_SECONDS)
    text = result.stdout.decode("ascii", errors="replace").strip()
    if result.ok and text.isdigit():
        return int(text)
    return attached


def wait_or_end(sandbox: Sandbox, ending: threading.Event) -> int:
    """Like ``wait``, but when ``ending`` is set first, kill the agent and return -1 (D70).

    The container is killed, not the attached client: the client then ends by itself and takes the
    terminal out of raw mode. What Claude Code switched on (the mouse, its screen) stays on, so the
    caller restores the terminal. Nothing here has to succeed, because ``stop`` follows and
    removes the container either way."""
    if sandbox.attached is None:
        raise ValueError("this sandbox was not started")
    while not ending.wait(POLL_SECONDS):
        if sandbox.attached.ended():
            return wait(sandbox)
    with contextlib.suppress(ProjectFenceError):
        if sandbox.podman(["kill", "--signal=KILL", agent_name(sandbox.session_id)]).ok:
            sandbox.attached.ended(KILLED_SECONDS)
    return -1


def stop(sandbox: Sandbox) -> None:
    """Remove the agent's container, then the relay, and every process in them. Safe to call
    twice (NFR-REL-001). Raises ``ProjectFenceError`` (exit 8) if a container is left."""
    _kill(sandbox)
    sandbox.remove(agent_name(sandbox.session_id))
    sandbox.remove(relay_name(sandbox.session_id))
    for handle in sandbox.tracked:
        handle.release()
    sandbox.tracked.clear()


def find_leftovers(environ: Mapping[str, str], cwd: Path) -> dict[str, tuple[str, ...]]:
    """Every ProjectFence container, by session ID: only names we give, with our label."""
    result = run(
        ["podman", "ps", "--all", f"--filter=label={LABEL}", "--format=json"],
        timeout=PODMAN_SECONDS,
        env=podman_env(environ),
        cwd=cwd,
    )
    if not result.ok:
        raise _sandbox_error("ProjectFence's containers could not be listed (podman ps failed)")
    try:
        entries = json.loads(result.stdout or b"[]")
    except ValueError:
        raise _sandbox_error("podman ps gave output ProjectFence cannot read") from None
    found: dict[str, list[str]] = {}
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        labels = entry.get("Labels") or {}
        session = labels.get(LABEL) if isinstance(labels, dict) else None
        if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
            continue
        ours = (agent_name(session), relay_name(session))
        for name in entry.get("Names") or []:
            if name in ours:
                found.setdefault(session, []).append(name)
    return {session: tuple(sorted(names)) for session, names in sorted(found.items())}
