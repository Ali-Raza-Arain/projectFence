"""Runtime prerequisites (ARCHITECTURE § 5, CLI_SPEC § 3.2): one ``Check`` per item, each with a
fix. Read-only: nothing here changes the system (FR-ENV-003). ``check`` shows these from T4.7.
"""

import os
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from projectfence.envcheck.checks import Check, Status
from projectfence.errors import ProjectFenceError
from projectfence.sandbox.podman import DEFAULT_IMAGE, podman_env
from projectfence.system.run import Result, run

CONTROLLERS = ("cpu", "memory", "pids")
MIN_SUBORDINATE_IDS = 65536


def _podman(environ: Mapping[str, str], args: Sequence[str]) -> Result:
    return run(["podman", *args], timeout=30, env=podman_env(environ), cwd="/")


@dataclass(frozen=True)
class Sources:
    """Where the checks read from; tests replace them."""

    podman: Callable[[Mapping[str, str], Sequence[str]], Result] = _podman
    subuid: Path = Path("/etc/subuid")
    subgid: Path = Path("/etc/subgid")
    cgroup_root: Path = Path("/sys/fs/cgroup")
    uid: int = -1
    user: str = ""

    def resolved_uid(self) -> int:
        return os.getuid() if self.uid < 0 else self.uid


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def check_podman(environ: Mapping[str, str], sources: Sources) -> Check:
    try:
        result = sources.podman(environ, ["--version"])
    except ProjectFenceError:
        result = None
    if result is None or not result.ok:
        return Check(Status.FAIL, "podman", "not found", "install podman: sudo apt install podman")
    version = result.stdout.decode("ascii", errors="replace").strip().rsplit(" ", 1)[-1]
    return Check(Status.OK, "podman", version[:32] or "found")


def _has_range(text: str | None, names: tuple[str, ...]) -> bool:
    for line in (text or "").splitlines():
        parts = line.strip().split(":")
        valid = len(parts) == 3 and parts[0] in names and parts[2].isdigit()
        if valid and int(parts[2]) >= MIN_SUBORDINATE_IDS:
            return True
    return False


def check_subordinate_ids(sources: Sources) -> Check:
    uid = sources.resolved_uid()
    names = (str(uid), sources.user) if sources.user else (str(uid),)
    if _has_range(_read(sources.subuid), names) and _has_range(_read(sources.subgid), names):
        return Check(Status.OK, "subordinate IDs", "present")
    return Check(
        Status.FAIL,
        "subordinate IDs",
        f"no range of at least {MIN_SUBORDINATE_IDS} in /etc/subuid and /etc/subgid",
        "sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 $USER",
    )


def check_cgroups(sources: Sources) -> Check:
    uid = sources.resolved_uid()
    path = sources.cgroup_root / f"user.slice/user-{uid}.slice/user@{uid}.service"
    present = set((_read(path / "cgroup.controllers") or "").split())
    missing = [name for name in CONTROLLERS if name not in present]
    if not missing:
        return Check(Status.OK, "cgroup limits", "cpu, memory and pids delegated")
    return Check(
        Status.FAIL,
        "cgroup limits",
        f"not delegated: {', '.join(missing)}",
        "delegate them to user sessions with systemd (see the install guide)",
    )


def check_image(environ: Mapping[str, str], sources: Sources, image: str | None) -> Check:
    name = image or DEFAULT_IMAGE
    try:
        present = sources.podman(environ, ["image", "exists", name]).ok
    except ProjectFenceError:
        present = False
    if present:
        return Check(Status.OK, "sandbox image", name)
    fix = (
        "run 'projectfence update'"
        if image is None
        else "pull or build that image yourself, or remove sandbox.image from the policy"
    )
    return Check(Status.FAIL, "sandbox image", f"missing: {name}", fix)


def check_binary(binary: Path | None) -> Check:
    fix = "run 'projectfence update'"
    if binary is None:
        return Check(Status.FAIL, "Claude Code binary", "not pinned yet", fix)
    try:
        mode = os.lstat(binary).st_mode
    except OSError:
        return Check(Status.FAIL, "Claude Code binary", "missing", fix)
    if not stat.S_ISREG(mode) or not mode & stat.S_IXUSR:
        return Check(Status.FAIL, "Claude Code binary", "not an executable file", fix)
    return Check(Status.OK, "Claude Code binary", binary.name)


def prerequisites(
    environ: Mapping[str, str],
    *,
    image: str | None,
    binary: Path | None,
    sources: Sources | None = None,
) -> list[Check]:
    """The runtime rows of ``check``: Podman, subordinate IDs, cgroup delegation, the image and
    the pinned Claude Code binary (ARCHITECTURE § 5)."""
    src = sources or Sources(user=environ.get("USER", ""))
    podman = check_podman(environ, src)
    rows = [podman, check_subordinate_ids(src), check_cgroups(src)]
    if podman.status is Status.OK:
        rows.append(check_image(environ, src, image))
    rows.append(check_binary(binary))
    return rows
