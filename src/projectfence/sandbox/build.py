"""Build ProjectFence's default sandbox image (FR-SBX-014, D56, T4.2).

Owner decisions (2026-12-14): the base is ``ubuntu:24.04`` by tag with ``--pull=newer``, so every
``update`` gets Ubuntu's fixes; the build is quiet with a 30-minute timeout; after a successful
build only our previous image (by ID) is removed, never anything else. This is the only place,
with ``update``, where ProjectFence downloads (NFR-SEC-002).
"""

import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.sandbox.podman import DEFAULT_IMAGE, podman_env
from projectfence.system.run import Result, run
from projectfence.system.text import escape_untrusted

CONTEXT = Path(__file__).parent / "image"
BUILD_SECONDS = 30 * 60.0
PODMAN_SECONDS = 60.0
TAIL_LINES = 10


class BuildFailed(ProjectFenceError):
    """The build failed (exit 6). ``tail`` is podman's last lines, already escaped."""

    def __init__(self, tail: str) -> None:
        super().__init__(
            "the sandbox image could not be built",
            "check the network and podman, then run 'projectfence update' again",
            Category.SANDBOX,
        )
        self.tail = tail


@dataclass(frozen=True)
class Built:
    image: str
    removed_old: bool


def _podman(environ: Mapping[str, str], args: list[str], cwd: str, timeout: float) -> Result:
    return run(
        ["podman", *args],
        timeout=timeout,
        env=podman_env(environ),
        cwd=cwd,
        category=Category.SANDBOX,
    )


def _image_id(environ: Mapping[str, str], cwd: str) -> str | None:
    result = _podman(
        environ, ["image", "inspect", "--format={{.Id}}", DEFAULT_IMAGE], cwd, PODMAN_SECONDS
    )
    text = result.stdout.decode("ascii", errors="replace").strip()
    return text if result.ok and text.isalnum() else None


def tail(result: Result) -> str:
    """The last lines of podman's output, escaped (they can hold downloaded text)."""
    text = (result.stdout + result.stderr).decode("utf-8", errors="replace")
    lines = [escape_untrusted(line) for line in text.splitlines()[-TAIL_LINES:]]
    return "\n".join(lines)


def build_default(environ: Mapping[str, str]) -> Built:
    """Build ``DEFAULT_IMAGE`` from ``image/Containerfile``. Raises ``BuildFailed`` (exit 6)."""
    with tempfile.TemporaryDirectory(prefix="projectfence-build-") as cwd:  # never a project
        old = _image_id(environ, cwd)
        result = _podman(
            environ,
            [
                "build",
                "--pull=newer",
                f"--tag={DEFAULT_IMAGE}",
                f"--file={CONTEXT / 'Containerfile'}",
                str(CONTEXT),
            ],
            cwd,
            BUILD_SECONDS,
        )
        if not result.ok:
            raise BuildFailed(tail(result))
        new = _image_id(environ, cwd)
        removed = False
        if old is not None and old != new:
            removed = _podman(environ, ["rmi", old], cwd, PODMAN_SECONDS).ok
    return Built(DEFAULT_IMAGE, removed)
