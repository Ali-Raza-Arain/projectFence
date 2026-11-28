"""Runtime prerequisites (ARCHITECTURE § 5, CLI_SPEC § 3.2): one ``Check`` per item, each with a
fix, used by ``check`` and ``run``. Nothing here changes the system (FR-ENV-003).

The image query is the one command that opens Podman's storage, and Podman may create that storage
on its first use. So ``check`` (``create_storage=False``) does not ask when there is none yet, and
says so (owner decision 2026-12-19). ``run`` always asks.
"""

import os
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from projectfence.envcheck.checks import Check, Status
from projectfence.errors import ProjectFenceError
from projectfence.sandbox.podman import DEFAULT_IMAGE, podman_env
from projectfence.system import xdg
from projectfence.system.run import Result, run

CONTROLLERS = ("cpu", "memory", "pids")
MIN_SUBORDINATE_IDS = 65536
MIN_PODMAN = (4, 9)  # the only tested version; older is refused (owner decision 2026-12-19)
_PODMAN_VERSION = re.compile(r"podman version (\d+)\.(\d+)")
_UPDATE = "run 'projectfence update'"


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
    text = result.stdout.decode("ascii", errors="replace").strip()[:64]
    match = _PODMAN_VERSION.match(text)
    if match is None:
        return Check(
            Status.FAIL, "podman", f"unexpected version text: {text}", "install podman 4.9 or newer"
        )
    shown = text.removeprefix("podman version ")
    if (int(match.group(1)), int(match.group(2))) < MIN_PODMAN:
        return Check(
            Status.FAIL, "podman", f"{shown} is older than 4.9", "install podman 4.9 or newer"
        )
    return Check(Status.OK, "podman", shown)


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
        return Check(Status.OK, "user ids", "subordinate ID ranges present")
    return Check(
        Status.FAIL,
        "user ids",
        f"no subordinate ID range of at least {MIN_SUBORDINATE_IDS} in /etc/subuid and /etc/subgid",
        "sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 $USER",
    )


def check_cgroups(sources: Sources) -> Check:
    uid = sources.resolved_uid()
    path = sources.cgroup_root / f"user.slice/user-{uid}.slice/user@{uid}.service"
    present = set((_read(path / "cgroup.controllers") or "").split())
    missing = [name for name in CONTROLLERS if name not in present]
    if not missing:
        return Check(Status.OK, "cgroups", "cpu, memory and pids delegated")
    return Check(
        Status.FAIL,
        "cgroups",
        f"not delegated: {', '.join(missing)}",
        "run 'sudo systemctl edit user@.service', add the lines [Service] and "
        "Delegate=cpu memory pids, then restart the machine",
    )


def _storage_exists(environ: Mapping[str, str]) -> bool:
    """Podman's rootless storage folder exists (its default place)."""
    try:
        return os.path.isdir(xdg.data_home(environ) / "containers" / "storage")
    except OSError:  # no home folder
        return False


def check_image(environ: Mapping[str, str], sources: Sources, image: str | None) -> Check:
    name = image or DEFAULT_IMAGE
    try:
        present = sources.podman(environ, ["image", "exists", name]).ok
    except ProjectFenceError:
        present = False
    if present:
        return Check(Status.OK, "image", name)
    fix = (
        _UPDATE
        if image is None
        else "pull or build that image yourself, or remove sandbox.image from the policy"
    )
    return Check(Status.FAIL, "image", f"missing: {name}", fix)


def check_binary(binary: Path | None) -> Check:
    if binary is None:
        return Check(Status.FAIL, "claude", "Claude Code is not pinned yet", _UPDATE)
    try:
        mode = os.lstat(binary).st_mode
    except OSError:
        return Check(Status.FAIL, "claude", "the pinned Claude Code is missing", _UPDATE)
    if not stat.S_ISREG(mode) or not mode & stat.S_IXUSR:
        return Check(
            Status.FAIL, "claude", "the pinned Claude Code is not an executable file", _UPDATE
        )
    return Check(Status.OK, "claude", f"Claude Code {binary.name}")


def host_checks(environ: Mapping[str, str], sources: Sources | None = None) -> list[Check]:
    """What the machine itself must offer: Podman, subordinate IDs and cgroup delegation. The
    sandbox and escape tests need these (TESTING_STRATEGY § 2)."""
    src = sources or Sources(user=environ.get("USER", ""))
    return [check_podman(environ, src), check_subordinate_ids(src), check_cgroups(src)]


def prerequisites(
    environ: Mapping[str, str],
    *,
    image: str | None,
    binary: Path | None,
    create_storage: bool = True,
    sources: Sources | None = None,
) -> list[Check]:
    """The runtime rows of ``check``: Podman, subordinate IDs, cgroup delegation, the image and
    the pinned Claude Code binary (ARCHITECTURE § 5). With ``create_storage=False``, the image
    query is skipped when it could make Podman create its storage."""
    src = sources or Sources(user=environ.get("USER", ""))
    rows = host_checks(environ, src)
    if rows[0].status is Status.OK:
        if create_storage or _storage_exists(environ):
            rows.append(check_image(environ, src, image))
        else:
            detail = "not checked: Podman has not been used yet"
            rows.append(Check(Status.WARN, "image", detail, _UPDATE))
    rows.append(check_binary(binary))
    return rows
