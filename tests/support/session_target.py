"""ProjectFence as a separate process, for the kill, ending and escape tests (T4.8). Run as a
script by ``support.session_runner``, never imported by pytest.

Usage: ``session_target.py <config.json> <command> [arguments]``. It runs the real CLI with:
- a script in place of Claude Code, and fake login and config folders (never the owner's);
- a chosen session ID, a terminal only if asked for, and small limits;
- an audit hook that records every connection and name lookup Python makes (NFR-SEC-002). What
  git and Podman do themselves is not seen;
- a ``stage`` at which it writes a marker and waits, so the test can kill it there, or where it
  fails (``fail_at``);
- the weakening of ``support.runtime_mutants``, if one is chosen.
"""

import functools
import json
import os
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from projectfence import auth
from projectfence.cli import main, run_command
from projectfence.policy.loader import Limits
from projectfence.sandbox import pin, podman
from projectfence.sessions import network, records
from projectfence.sessions import run as run_mod

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from support import runtime_mutants

CONFIG = json.loads(Path(sys.argv[1]).read_text())
BASE = Path(CONFIG["base"])
STAGE = CONFIG["stage"]
LOOKUPS = ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr")
_connections = os.open(CONFIG["connections"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)


def _record(event: str, args: tuple[Any, ...]) -> None:
    network_address = (
        event in ("socket.connect", "socket.sendto", "socket.sendmsg")
        and len(args) > 1
        and isinstance(args[1], tuple)  # a Unix socket's address is text
    )
    if event in LOOKUPS or network_address or event == "projectfence.test.armed":
        os.write(_connections, f"{event} {args[1:]!r}\n".encode())


sys.addaudithook(_record)
sys.audit("projectfence.test.armed")


def _reached(stage: str) -> None:
    """At the chosen stage: fail, or tell the test and wait to be killed."""
    if stage == CONFIG["fail_at"]:
        raise OSError("simulated")
    if stage != STAGE:
        return
    Path(CONFIG["reached"]).write_text(stage)
    while True:
        time.sleep(60)


def _after(stage: str, real: Callable[..., Any]) -> Callable[..., Any]:
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        result = real(*args, **kwargs)
        _reached(stage)
        return result

    return wrapped


def _before(stage: str, real: Callable[..., Any]) -> Callable[..., Any]:
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        _reached(stage)
        return real(*args, **kwargs)

    return wrapped


def _open_sandbox(spec: podman.Spec, environ: Any, **kwargs: Any) -> podman.Sandbox:
    limits = Limits(**CONFIG["limits"])
    before = _before("created", kwargs.pop("before_attach"))
    return podman.start(
        replace(spec, tty=CONFIG["tty"], limits=limits), environ, before_attach=before, **kwargs
    )


def _patch() -> None:
    fake = Path(CONFIG["claude"])
    pin.current_binary = lambda environ: fake
    pin.current = lambda environ: "fake"
    auth.project_config = lambda environ, project: BASE / "claude-config"
    auth.credentials_file = lambda environ: BASE / "credentials.json"
    records.new_id = lambda environ: CONFIG["id"]
    run_mod.copy_files = _after("copy", run_mod.copy_files)
    network.start = _after("gateway", network.start)
    run_mod._fail = _after("failed", run_mod._fail)
    podman._wait_ready = _after("relay", podman._wait_ready)
    podman.stop = _before("teardown", podman.stop)
    run_command.run_session = functools.partial(run_mod.run_session, open_sandbox=_open_sandbox)
    logs = Path(os.environ["XDG_STATE_HOME"]) / "projectfence" / "logs"
    runtime_mutants.install(runtime_mutants.Host(BASE, Path(CONFIG["project"]), logs))


_patch()
code = main(sys.argv[2:])
runtime_mutants.after_command()
sys.exit(code)
