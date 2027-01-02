"""Test-only weakenings of the real runtime (T4.8). Each removes one control; the sandbox and
escape tests must then fail (golden rule 9). Never in product code.

``PROJECTFENCE_TEST_MUTANT=<name>`` picks one; ``tests/escape/mutation_run.py`` runs them all.
"""

import os
import shutil
import socket
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from projectfence.changes import diff
from projectfence.cli import apply_command, review_command
from projectfence.policy import approval
from projectfence.sandbox import podman
from projectfence.sessions import network, recovery
from projectfence.sessions import run as run_mod

VARIABLE = "PROJECTFENCE_TEST_MUTANT"
# A mutant that exposes the real home folder, not a test folder. It runs only in a throwaway VM, and
# only when this variable is "1" as well (owner decision, T6.6).
REAL_HOME_OK = "PROJECTFENCE_TEST_REAL_HOME_OK"
CANARY_NAME = "PF_TEST_CANARY"
CANARY = "obviously-fake-canary-0000"

AGENT = frozenset(
    {
        "home",
        "original",
        "env",
        "capabilities",
        "privileges",
        "limits",
        "runtime-socket",
        "log",
        "gateway",
        "sys",
        "hosts",
        "read-only",
    }
)
VM_ONLY = frozenset({"real-home"})
OTHER = frozenset(
    {
        "network",
        "cwd",
        "no-stop",
        "no-recovery",
        "no-gateway-cleanup",
        "connect",
        "process",
        "detach",
        "excluded",
        "history",
        "approval",
        "escape",
        "apply-checks",
        "host-git",
        "stand-in",
        "on-block",
    }
)


@dataclass(frozen=True)
class Host:
    """The host folders a weakening may expose: test folders only, never the owner's."""

    base: Path
    project: Path
    logs: Path


def active() -> str:
    name = os.environ.get(VARIABLE, "")
    if name and name not in AGENT | OTHER | VM_ONLY:
        raise ValueError(f"unknown {VARIABLE} {name!r}")
    if name in VM_ONLY and os.environ.get(REAL_HOME_OK) != "1":
        raise ValueError(
            f"{name!r} exposes the real home folder: only in a throwaway VM, with {REAL_HOME_OK}=1"
        )
    return name


def _without(args: list[str], *prefixes: str) -> list[str]:
    kept = [arg for arg in args if not arg.startswith(prefixes)]
    if len(kept) == len(args):
        raise AssertionError(f"the mutant found nothing to remove: {prefixes}")
    return kept


def _same_path(path: Path, *, read_only: bool) -> str:
    return podman.mount(path, str(path), read_only=read_only)


def _weaken(name: str, args: list[str], spec: podman.Spec, host: Host) -> list[str]:
    removed = {
        "capabilities": ("--cap-drop=",),
        "privileges": ("--security-opt=no-new-privileges",),
        "limits": ("--memory", "--cpus=", "--pids-limit="),
        "sys": (podman.SYS_COVER,),
        "hosts": (podman.hosts_mount(),),
    }
    if name in removed:
        return _without(args, *removed[name])
    if name == "read-only":
        inside = f"destination={podman.WORKSPACE}/"
        kept = [arg for arg in args if inside not in arg]
        if len(kept) == len(args):
            raise AssertionError("the mutant found no read-only file")
        return kept
    added = {
        "home": lambda: _same_path(host.base, read_only=True),
        "real-home": lambda: _same_path(Path(os.environ["HOME"]), read_only=True),
        "original": lambda: _same_path(host.project, read_only=False),
        "env": lambda: f"--env={CANARY_NAME}={CANARY}",
        "runtime-socket": lambda: podman.mount(
            spec.gateway_dir / "gw.sock", "/run/docker.sock", read_only=False
        ),
        "log": lambda: _same_path(host.logs, read_only=False),
        "gateway": lambda: podman.mount(spec.gateway_dir, podman.GATEWAY, read_only=True),
    }
    return [args[0], added[name](), *args[1:]]


def install(host: Host, set_attr: Callable[[Any, str, Any], None] = setattr) -> None:
    """Weaken the runtime as the variable says; without it, change nothing."""
    name = active()
    if name in AGENT | VM_ONLY:
        real_create = podman.create_args

        def create_args(spec: podman.Spec) -> tuple[list[str], dict[str, str]]:
            args, secret = real_create(spec)
            return _weaken(name, args, spec, host), secret

        set_attr(podman, "create_args", create_args)
    elif name == "network":
        real_relay = podman.relay_args
        set_attr(podman, "relay_args", lambda spec: _without(real_relay(spec), "--network=none"))
    elif name == "detach":
        set_attr(podman, "NO_DETACH", "--detach-keys=ctrl-p,ctrl-q")
    elif name == "cwd":
        real_attached = podman.run_attached
        set_attr(
            podman,
            "run_attached",
            lambda args, *, env, cwd: real_attached(args, env=env, cwd=host.project),
        )
    elif name == "no-stop":
        set_attr(podman, "stop", lambda sandbox: None)
        set_attr(podman.Sandbox, "remove", lambda self, container: None)
    elif name == "no-recovery":
        set_attr(recovery, "remove_sandbox", lambda session_id, environ: None)
    elif name == "no-gateway-cleanup":
        set_attr(recovery, "remove_leftover", lambda environ, session_id: None)
    else:
        _install_on_the_host(name, host, set_attr)


def _install_on_the_host(name: str, host: Host, set_attr: Callable[[Any, str, Any], None]) -> None:
    """The controls that are ProjectFence's own, around the sandbox (T6.2)."""
    if name == "excluded":
        real_load = run_mod.load

        def load_open(root: Path) -> Any:  # a replaced path stays out, or the copy stops there
            policy = real_load(root)
            return replace(policy, exclude=tuple(path for path, _ in policy.replacements))

        set_attr(run_mod, "load", load_open)
    elif name == "history":
        real_create = run_mod.create_repositories

        def create_repositories(session_dir: Path) -> None:
            real_create(session_dir)
            shutil.rmtree(session_dir / "workspace" / ".git")
            shutil.copytree(host.project / ".git", session_dir / "workspace" / ".git")

        set_attr(run_mod, "create_repositories", create_repositories)
    elif name == "approval":
        set_attr(approval, "is_approved", lambda root, policy, environ: True)
    elif name == "escape":
        set_attr(diff, "escape_untrusted", lambda text, **kwargs: text)
    elif name == "apply-checks":
        set_attr(apply_command, "problems", lambda *args: ())
    elif name == "stand-in":  # the real file at the excluded path, not the one that stands in
        real_policy = run_mod.load

        def load(root: Path) -> Any:
            policy = real_policy(root)
            if not policy.replacements:
                raise AssertionError("the mutant found no replacement")
            return replace(policy, replacements=tuple((p, p) for p, _ in policy.replacements))

        set_attr(run_mod, "load", load)
        set_attr(run_mod, "require_stand_ins", lambda project, policy: None)
    elif name == "on-block":
        set_attr(network.Tripwire, "trip", lambda self, host, port: None)
    elif name == "host-git":
        real_change_set = review_command.change_set

        def change_set(session_dir: Path, root: Path) -> Any:
            workspace = session_dir / "workspace"
            subprocess.run(["git", "status"], cwd=workspace, capture_output=True, check=False)
            return real_change_set(session_dir, root)

        set_attr(review_command, "change_set", change_set)


def after_command() -> None:
    """Called in the ProjectFence process once its command has ended."""
    if active() == "connect":
        with socket.socket() as probe:
            probe.connect_ex(("127.0.0.1", 9))
    elif active() == "process":
        subprocess.Popen(["sleep", "30"], start_new_session=True)
