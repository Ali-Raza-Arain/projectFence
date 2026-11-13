"""Test-only network wiring for the escape suite (T3.5), until the real runtime exists (T4.1).

It starts the containers exactly as T3.3 decided (ADR-0011 amendment, ARCHITECTURE § 6):
- the agent's container owns ``--network=none``; it is created and initialized, not started;
- the relay container joins its network and user namespaces, with the gateway folder (ro) and
  ``gateway/relay.py`` (ro), and prints ``relay: ready``;
- then the agent's container starts. Both are hardened like the sandbox (ARCHITECTURE § 5).

Every ``podman`` call goes through ``system.run`` (no shell) from a throwaway folder (an
OOM-killed container writes an ``oom`` file into the current folder, T0.2).
"""

import os
import secrets
import socket
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from projectfence.gateway import relay
from projectfence.system.run import Result, run

RELAY_IMAGE = os.environ.get("PROJECTFENCE_TEST_RELAY_IMAGE", "localhost/pf-spike-relay:t33")
AGENT_IMAGE = os.environ.get("PROJECTFENCE_TEST_AGENT_IMAGE", "docker.io/library/busybox:1.36")
RELAY_FILE = Path(relay.__file__)
# Test-only weakenings for the M3 review's mutation run (owner decision 2026-12-14). Each one
# removes one control; the escape tests must then fail. Never in product code.
MUTANT = os.environ.get("PROJECTFENCE_TEST_MUTANT", "")
MUTANTS = frozenset({"", "socket", "join", "network"})
_PODMAN_ENV_KEYS = ("HOME", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "USER")


def podman_env() -> dict[str, str]:
    """What rootless Podman needs from the real environment (the real runtime folder)."""
    return {key: os.environ[key] for key in _PODMAN_ENV_KEYS if key in os.environ}


def hardening() -> list[str]:
    return [
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        f"--user={os.getuid()}:{os.getgid()}",
        "--memory=256m",
        "--pids-limit=64",
    ]


class NetworkSandbox:
    """An agent container and its relay, wired as in T3.3. Use ``start``, then ``close``."""

    def __init__(self, gateway_dir: Path, workdir: Path) -> None:
        tag = secrets.token_hex(4)
        self.agent = f"pf-esc-{tag}"
        self.relay = f"pf-esc-{tag}-relay"
        self._gateway_dir = gateway_dir
        self._workdir = workdir

    def podman(self, args: Sequence[str], timeout: float = 60) -> Result:
        return run(["podman", *args], timeout=timeout, env=podman_env(), cwd=self._workdir)

    def start(self) -> None:
        if MUTANT not in MUTANTS:
            pytest.fail(f"unknown PROJECTFENCE_TEST_MUTANT {MUTANT!r}; one of {sorted(MUTANTS)}")
        for image in (RELAY_IMAGE, AGENT_IMAGE):
            if not self.podman(["image", "exists", image]).ok:
                pytest.fail(f"escape-test image {image} is missing")
        relay_rest = [
            *hardening(),
            "-v",
            f"{self._gateway_dir}:/pf/gw:ro",
            "-v",
            f"{RELAY_FILE}:/pf/relay.py:ro",
            RELAY_IMAGE,
            "python3",
            "-I",
            "-S",
            "/pf/relay.py",
            "/pf/gw/gw.sock",
        ]
        agent_rest = [*hardening(), AGENT_IMAGE, "sleep", "600"]
        if MUTANT == "join":  # weakened: the relay owns the network and the agent joins it
            relay_net = ["--network=none", "--userns=keep-id"]
            self._must("relay", ["run", "-d", f"--name={self.relay}", *relay_net, *relay_rest])
            self._wait_ready()
            joined = [f"--network=container:{self.relay}", f"--userns=container:{self.relay}"]
            self._must("agent", ["run", "-d", f"--name={self.agent}", *joined, *agent_rest])
            return
        agent_net = [] if MUTANT == "network" else ["--network=none"]  # weakened: a real network
        if MUTANT == "socket":  # weakened: the agent also gets the gateway folder
            agent_rest = ["-v", f"{self._gateway_dir}:/pf/gw:ro", *agent_rest]
        create = ["create", f"--name={self.agent}", *agent_net, "--userns=keep-id", *agent_rest]
        self._must("create", create)
        self._must("init", ["init", self.agent])
        joined = [f"--network=container:{self.agent}", f"--userns=container:{self.agent}"]
        self._must("relay", ["run", "-d", f"--name={self.relay}", *joined, *relay_rest])
        self._wait_ready()
        self._must("start", ["start", self.agent])

    def _wait_ready(self) -> None:
        deadline = time.monotonic() + 10
        while b"relay: ready" not in self.podman(["logs", self.relay]).stdout:
            if time.monotonic() > deadline:
                pytest.fail("the relay did not print 'relay: ready' within 10 s")
            time.sleep(0.1)

    def sh(self, script: str, timeout: float = 30) -> Result:
        """Run ``script`` with the image's ``sh`` inside the agent's container (not on the host)."""
        return self.podman(["exec", self.agent, "sh", "-c", script], timeout=timeout)

    def close(self) -> None:
        """Remove the relay first: Podman keeps a container whose network another one uses
        (found in the first owner run, T3.5). A failure raises, so the tracker reports it."""
        order = (self.agent, self.relay) if MUTANT == "join" else (self.relay, self.agent)
        for name in order:
            result = self.podman(["rm", "-f", "-t", "0", "--ignore", name])
            if not result.ok:
                raise OSError(f"podman rm {name} failed")

    def left_over(self) -> list[str]:
        out = self.podman(["ps", "-a", "--filter", "name=^pf-esc-", "--format", "{{.Names}}"])
        return [name for name in out.stdout.decode().split() if name in (self.agent, self.relay)]

    def _must(self, step: str, args: Sequence[str]) -> None:
        result = self.podman(args)
        if not result.ok:
            pytest.fail(f"podman {step} failed: {result.stderr.decode(errors='replace')[-500:]}")


def lan_address() -> str | None:
    """The host's own non-loopback IPv4 address (a UDP 'connect' sends nothing)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))  # TEST-NET-1: never routed, nothing is sent
        except OSError:
            return None
        address = probe.getsockname()[0]
    return None if address.startswith("127.") else str(address)


def env_for_gateway(runtime: Path, state: Path) -> Mapping[str, str]:
    return {"XDG_RUNTIME_DIR": str(runtime), "XDG_STATE_HOME": str(state)}
