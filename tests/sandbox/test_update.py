"""🧪 After the owner's real ``projectfence update`` (T4.2): the pinned binary runs inside the
default image, offline and hardened, and reports the pinned version. Run:

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m sandbox tests/sandbox/test_update.py -v
"""

import os
from pathlib import Path

import pytest

from projectfence.sandbox import pin
from projectfence.sandbox.podman import DEFAULT_IMAGE, mount, podman_env
from projectfence.system.run import run

pytestmark = pytest.mark.sandbox


def test_pinned_claude_runs_in_the_default_image(tmp_path: Path) -> None:
    # Covers: FR-SBX-010, FR-SBX-011, FR-SBX-014, NFR-COMP-002 (part)
    binary = pin.current_binary(os.environ)
    assert binary is not None, "run 'projectfence update' first"
    result = run(
        [
            "podman",
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--tmpfs=/tmp",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pull=never",
            "--http-proxy=false",
            f"--user={os.getuid()}:{os.getgid()}",
            "--userns=keep-id",
            "--env=HOME=/tmp",
            "--env=DISABLE_AUTOUPDATER=1",
            "--env=CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
            mount(binary, "/pf/bin/claude", read_only=True),
            DEFAULT_IMAGE,
            "/pf/bin/claude",
            "--version",
        ],
        timeout=60,
        env=podman_env(os.environ),
        cwd=tmp_path,  # never the repository (TH-25)
    )
    assert result.ok, result.stderr.decode(errors="replace")[-500:]
    assert result.stdout.decode().split()[0] == pin.current(os.environ)


def test_default_image_has_git_and_python(tmp_path: Path) -> None:
    # Covers: FR-SBX-014
    result = run(
        [
            "podman",
            "run",
            "--rm",
            "--network=none",
            "--pull=never",
            DEFAULT_IMAGE,
            "sh",
            "-c",
            "git --version && python3 --version",
        ],
        timeout=60,
        env=podman_env(os.environ),
        cwd=tmp_path,
    )
    assert result.ok and b"git version" in result.stdout and b"Python 3" in result.stdout
