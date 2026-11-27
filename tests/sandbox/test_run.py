"""🧪 ``run`` with the real runtime (T4.5): the start time of NFR-PERF-001 on generated
repositories, through the real code (lock, checks, copy, baseline, gateway, relay, sandbox).
The "Claude Code" here is a script that exits at once; the real pinned binary is not used.
Run (prints the times):

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m sandbox tests/sandbox/test_run.py -v -s

Needs ``projectfence update`` first (the default image). Sessions are made in the real data
folder (Podman needs the real ``XDG_DATA_HOME``) and removed at the end of each test.
"""

import os
import time
from collections.abc import Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from projectfence.audit import log_path
from projectfence.envcheck import Check
from projectfence.policy import Policy
from projectfence.sandbox import pin, podman
from projectfence.sessions import records
from projectfence.sessions.run import run_session
from projectfence.system.git import git
from projectfence.system.run import run
from projectfence.system.tracker import TRACKER
from projectfence.workspace.copy import remove_session_folder
from support.repos import commit, new_repo

pytestmark = pytest.mark.sandbox

LIMITS = {5_000: 10.0, 50_000: 30.0}  # NFR-PERF-001, seconds


class Ui:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def checks_failed(self, rows: Sequence[Check]) -> None:
        self.lines += [f"{row.name}: {row.detail}" for row in rows]

    def approve(self, root: Path, policy: Policy) -> bool:
        return True

    def line(self, text: str) -> None:
        self.lines.append(text)


def generate(base: Path, count: int) -> Path:
    repo = new_repo(base / f"repo-{count}")
    for index in range(count):
        folder = repo / f"d{index // 100:04d}"
        folder.mkdir(exist_ok=True)
        (folder / f"f{index}.txt").write_text(f"file {index}\n")
    git(["add", "-A"], cwd=repo, timeout=600)
    commit(repo, "generated")
    return repo


def agent_state(spec: podman.Spec, environ: Any) -> str:
    """What Podman knows about the agent container, for a start failure (T4.5 owner run 2)."""
    name = podman.agent_name(spec.session_id)
    fields = "{{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} {{.State.Error}}"
    env = podman.podman_env(environ)
    found = [
        run(
            ["podman", "inspect", f"--format={fields}", name],
            timeout=30,
            env=env,
            cwd=spec.session_dir,
        ),
        run(["podman", "logs", name], timeout=30, env=env, cwd=spec.session_dir),
    ]
    files = sorted(path.name for path in spec.session_dir.iterdir())
    return "\n".join(["agent:", *(podman.output_tail(r, 20) for r in found), f"files: {files}"])


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = tmp_path / "claude-fake"
    script.write_text("#!/bin/sh\nexit 0\n")
    script.chmod(0o755)
    monkeypatch.setattr(pin, "current_binary", lambda env: script)
    monkeypatch.setattr(pin, "current", lambda env: "fake")
    return script


@pytest.fixture
def cleanup() -> Iterator[list[str]]:
    made: list[str] = []
    yield made
    TRACKER.teardown()
    for session_id in made:
        remove_session_folder(os.environ, session_id)
        log_path(session_id, os.environ).unlink(missing_ok=True)


@pytest.mark.parametrize("count", sorted(LIMITS))
def test_start_time(
    tmp_path: Path,
    fake_claude: Path,
    cleanup: list[str],
    count: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Covers: NFR-PERF-001, FR-SES-001 (part), FR-SES-005 (part)
    repo = generate(tmp_path, count)
    monkeypatch.chdir(tmp_path)
    attached: list[float] = []

    def timed_start(spec: podman.Spec, environ: Any, **kw: Any) -> podman.Sandbox:
        before = kw.pop("before_attach")

        def mark() -> None:
            before()
            attached.append(time.monotonic())

        spec = replace(spec, tty=False)
        try:
            return podman.start(spec, environ, before_attach=mark, **kw)
        except podman.StartFailed as failed:
            failed.tail += "\n" + agent_state(spec, environ)
            raise

    began = time.monotonic()
    ui = Ui()
    try:
        ended = run_session(repo, dict(os.environ), ui, open_sandbox=timed_start)
    except podman.StartFailed as failed:
        pytest.fail(f"{failed.message}\npodman said:\n{failed.tail}")
    cleanup.append(ended.session_id)
    seconds = attached[0] - began
    limit = LIMITS[count]
    print(f"\n{count} files: start {seconds:.1f} s (limit {limit:.0f} s); " + " | ".join(ui.lines))
    assert seconds < LIMITS[count]
    assert ended.changed_files == 0
    assert records.read(os.environ, ended.session_id).state is records.State.ENDED
