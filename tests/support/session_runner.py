"""Drives ``session_target.py`` and looks at what it leaves on the machine (T4.8).

Sessions live in the real data folder, because Podman keeps its images there; each gets a new ID,
and ``cleanup`` removes only what carries that ID. The project, the login, the logs and the
"home" are test folders.
"""

import contextlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from projectfence.policy.approval import FOLDER, project_id
from projectfence.sandbox import podman
from projectfence.sessions import records
from projectfence.system.git import git
from projectfence.system.run import run
from support.repos import commit, new_repo
from support.runtime_mutants import CANARY, CANARY_NAME
from support.terminals import converse

TARGET = Path(__file__).with_name("session_target.py")
WORK = "agent-work.txt"
LIMITS = {"memory_mib": 256, "cpus": 1, "pids": 64}
START_SECONDS = 60.0
GONE_SECONDS = 10.0  # for the kernel and Podman to finish with a removed container


def wait_until(condition: Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def snapshot(root: Path) -> dict[str, tuple[int, int, bytes]]:
    """Every path under ``root`` (``.git`` too): its mode, change time and content."""
    found = {}
    for folder, dirs, names in os.walk(root):
        for name in [*dirs, *names]:
            path = Path(folder) / name
            info = path.lstat()
            content = path.read_bytes() if stat.S_ISREG(info.st_mode) else b""
            found[str(path.relative_to(root))] = (info.st_mode, info.st_mtime_ns, content)
    info = root.lstat()
    found["."] = (info.st_mode, info.st_mtime_ns, b"")
    return found


class Runner:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.id = records.new_id(os.environ)
        self.marker = f"pf-marker-{self.id}"
        self.project = new_repo(base / "project")
        (self.project / "README.md").write_text("original\n")
        commit_all(self.project)
        self.ssh_key = base / "home" / ".ssh" / "id_fake"
        self.neighbour = base / "neighbour.txt"
        self.ssh_key.parent.mkdir(parents=True)
        self.ssh_key.write_text("obviously-fake-key-0000\n")
        self.neighbour.write_text("another project\n")
        (base / "claude-config").mkdir(mode=0o700)
        (base / "credentials.json").write_text('{"fake": "obviously-not-a-credential"}')
        self.reached = base / "reached"
        self.connections = base / "connections"
        self.claude = base / "claude-fake"
        self.before = snapshot(self.project)
        self._started: list[subprocess.Popen[bytes]] = []

    # --- where things are ----------------------------------------------------------------------

    @property
    def session_dir(self) -> Path:
        return records.sessions_folder(os.environ) / self.id

    @property
    def workspace(self) -> Path:
        return self.session_dir / "workspace"

    @property
    def gateway_dir(self) -> Path:
        return Path(os.environ["XDG_RUNTIME_DIR"]) / "projectfence" / self.id

    @property
    def log(self) -> Path:
        return self.base / "state" / "projectfence" / "logs" / f"{self.id}.jsonl"

    # --- running -------------------------------------------------------------------------------

    def script(self, text: str) -> None:
        self.claude.write_text(text)
        self.claude.chmod(0o755)

    def script_that(self, ending: str) -> None:
        """An agent that leaves a background process, writes some work, then runs ``ending``."""
        self.script(
            "#!/bin/sh\n"
            f"setsid sh -c 'sleep 600; :' {self.marker} >/dev/null 2>&1 &\n"
            f"echo work > /workspace/{WORK}\n"
            f"{ending}\n"
        )

    @property
    def forever(self) -> str:
        return f"sh -c 'sleep 600; :' {self.marker}"

    def start(
        self, *command: str, stage: str = "", fail_at: str = "", terminal: int | None = None
    ) -> "subprocess.Popen[bytes]":
        config = {
            "base": str(self.base),
            "project": str(self.project),
            "id": self.id,
            "claude": str(self.claude),
            "reached": str(self.reached),
            "connections": str(self.connections),
            "limits": LIMITS,
            "stage": stage,
            "fail_at": fail_at,
            "tty": terminal is not None,
        }
        path = self.base / "config.json"
        path.write_text(json.dumps(config))
        environ = {
            **os.environ,
            "XDG_STATE_HOME": str(self.base / "state"),
            CANARY_NAME: CANARY,
        }
        with (self.base / "output.txt").open("wb") as output:  # no pipe: an orphan would hold it
            proc = subprocess.Popen(
                [sys.executable, str(TARGET), str(path), *command],
                stdin=subprocess.DEVNULL if terminal is None else terminal,
                stdout=output if terminal is None else terminal,
                stderr=output if terminal is None else terminal,
                cwd=self.project,
                env=environ,
                start_new_session=True,
            )
        self._started.append(proc)
        return proc

    def finish(self, *command: str, fail_at: str = "") -> int:
        return self.start(*command, fail_at=fail_at).wait(timeout=120)

    def on_terminal(self, *command: str, answer: str = "y\n") -> tuple[int, bytes]:
        """Run ``command`` on a terminal and answer its question: exit code and output."""
        return converse(lambda fd: self.start(*command, terminal=fd), answer=answer, seconds=120)

    def output(self) -> str:
        return (self.base / "output.txt").read_text(errors="replace")

    def wait_for_stage(self, proc: "subprocess.Popen[bytes]") -> None:
        self._wait(proc, self.reached.exists)

    def wait_for_agent(self, proc: "subprocess.Popen[bytes]") -> None:
        """The agent has written its work, and both its processes run."""
        work = self.workspace / WORK
        self._wait(proc, lambda: work.exists() and len(self.agent_processes()) >= 2)

    def _wait(self, proc: "subprocess.Popen[bytes]", condition: Callable[[], bool]) -> None:
        done = wait_until(lambda: condition() or proc.poll() is not None, START_SECONDS)
        assert done and proc.poll() is None, f"ProjectFence did not get there:\n{self.output()}"

    # --- what is there -------------------------------------------------------------------------

    def containers(self) -> tuple[str, ...]:
        return podman.find_leftovers(os.environ, self.base).get(self.id, ())

    def _processes(self, *needles: str) -> list[str]:
        found = []
        for entry in Path("/proc").iterdir():
            if entry.name.isdigit():
                with contextlib.suppress(OSError):
                    line = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode("latin-1")
                    if any(needle in line for needle in needles):
                        found.append(line)
        return found

    def agent_processes(self) -> list[str]:
        return self._processes(self.marker)

    def processes(self) -> list[str]:
        """The agent's processes, and every Podman process of this session."""
        return self._processes(self.marker, podman.agent_name(self.id))

    def assert_nothing_runs(self) -> None:
        assert self.containers() == ()
        wait_until(lambda: not self.processes(), GONE_SECONDS)
        assert self.processes() == []
        assert not self.gateway_dir.exists()

    def assert_original_unchanged(self) -> None:
        assert snapshot(self.project) == self.before

    def state(self) -> records.State:
        return records.read(os.environ, self.id).state

    def made_connections(self) -> list[str]:
        lines = self.connections.read_text().splitlines()
        assert lines[0].startswith("projectfence.test.armed"), "the hook was not active"
        return lines[1:]

    def cleanup(self) -> None:
        """Remove everything of this session, without the product's own teardown."""
        for proc in self._started:
            if proc.poll() is None:
                proc.send_signal(signal.SIGKILL)
            proc.wait()
        for name in (podman.agent_name(self.id), podman.relay_name(self.id)):
            run(
                ["podman", "rm", "--force", "--time=0", "--ignore", name],
                timeout=60,
                env=podman.podman_env(os.environ),
                cwd=self.base,
            )
        shutil.rmtree(self.session_dir, ignore_errors=True)
        shutil.rmtree(self.gateway_dir, ignore_errors=True)
        for folder in ("locks", FOLDER):
            of_project = records.sessions_folder(os.environ).parent / folder
            (of_project / project_id(self.project)).unlink(missing_ok=True)


def commit_all(repo: Path) -> None:
    git(["add", "-A"], cwd=repo)
    commit(repo, "original")
