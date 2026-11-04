"""Machine checks: the OS, the AppArmor label, git, and the XDG folders (CLI_SPEC § 3.2)."""

import enum
import os
import platform
import re
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from projectfence.errors import Category, ExitCode, ProjectFenceError
from projectfence.system import xdg
from projectfence.system.git import git

MIN_GIT = (2, 43)  # the only tested version (T0.6); older is refused (owner decision 2026-12-07)
_GIT_VERSION = re.compile(r"git version (\d+)\.(\d+)")
_LABEL_FILES = ("/proc/self/attr/apparmor/current", "/proc/self/attr/current")


class Status(enum.Enum):
    OK = "ok"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class Check:
    """One row of ``check``. ``category`` decides the exit code of a ``fail``."""

    status: Status
    name: str
    detail: str
    fix: str | None = None
    category: Category = Category.ENVIRONMENT
    paths: tuple[str, ...] = field(default=())  # listed under the row, such as excluded files


def _read_label() -> str | None:
    """The AppArmor label of this process, or ``None`` when AppArmor gives none."""
    for name in _LABEL_FILES:
        try:
            with open(name, "rb") as handle:
                text = handle.read(4096).decode("utf-8", "replace").strip("\0\n ")
        except OSError:
            continue
        if text:
            return text
    return None


def _git_version() -> str:
    return git(["--version"]).stdout.decode("utf-8", "replace").strip()


@dataclass(frozen=True)
class Sources:
    """Where the facts come from. Tests replace each one."""

    os_release: Callable[[], Mapping[str, str]] = platform.freedesktop_os_release
    apparmor_label: Callable[[], str | None] = _read_label
    git_version: Callable[[], str] = _git_version


def check_os(sources: Sources) -> Check:
    """FR-ENV-004: the OS and its version; anything but Ubuntu 24.04 is untested."""
    try:
        release = sources.os_release()
    except OSError:
        release = {}
    name = release.get("PRETTY_NAME") or release.get("NAME") or "unknown (no /etc/os-release)"
    if release.get("ID") == "ubuntu" and release.get("VERSION_ID") == "24.04":
        return Check(Status.OK, "os", name)
    return Check(
        Status.WARN,
        "os",
        f"{name} is untested; ProjectFence is tested on Ubuntu 24.04",
        "it may work; use Ubuntu 24.04 for a tested setup",
    )


def check_apparmor(sources: Sources) -> Check:
    """FR-ENV-006: warn when this process is confined, such as by an IDE's snap profile."""
    label = sources.apparmor_label()
    if label is None:
        return Check(Status.OK, "apparmor", "no label (AppArmor is not active)")
    if label == "unconfined":
        return Check(Status.OK, "apparmor", label)
    return Check(
        Status.WARN,
        "apparmor",
        f"{label}: the sandbox may behave differently than in a normal terminal",
        "run ProjectFence from a normal terminal, not from an IDE's built-in terminal",
    )


def check_git(sources: Sources) -> Check:
    """git must be present and at least ``MIN_GIT``."""
    try:
        text = sources.git_version()
    except ProjectFenceError as exc:
        return Check(Status.FAIL, "git", exc.message, exc.fix)
    match = _GIT_VERSION.match(text)
    if match is None:
        return Check(Status.FAIL, "git", f"unexpected version text: {text}", "install git 2.43")
    version = (int(match.group(1)), int(match.group(2)))
    shown = text.removeprefix("git version ")
    if version < MIN_GIT:
        return Check(
            Status.FAIL,
            "git",
            f"{shown} is older than 2.43",
            "install git 2.43 or newer",
        )
    return Check(Status.OK, "git", shown)


def _writable_folder(path: Path) -> str | None:
    """Why ProjectFence could not use ``path`` as its own folder, or ``None``. Creates nothing."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        parent = path.parent
        while not parent.exists() and parent != parent.parent:
            parent = parent.parent
        if not os.access(parent, os.W_OK | os.X_OK):
            return f"{parent} is not writable, so {path} cannot be created"
        return None
    except OSError as exc:
        return f"{path} cannot be read ({exc.strerror})"
    if not stat.S_ISDIR(info.st_mode):
        return f"{path} is not a folder"
    if info.st_uid != os.getuid():
        return f"{path} is owned by someone else"
    if not os.access(path, os.W_OK | os.X_OK):
        return f"{path} is not writable"
    return None


def check_folders(environ: Mapping[str, str]) -> Check:
    """The data and state folders can be created or used (ARCHITECTURE § 4.1)."""
    try:
        folders = (xdg.data_home(environ) / xdg.APP, xdg.state_home(environ) / xdg.APP)
    except OSError:
        return Check(Status.FAIL, "folders", "no home folder", "set HOME to your home folder")
    for folder in folders:
        problem = _writable_folder(folder)
        if problem is not None:
            return Check(
                Status.FAIL, "folders", problem, "make the folder yours and writable, or set XDG_*"
            )
    return Check(Status.OK, "folders", ", ".join(str(f) for f in folders))


def machine_checks(environ: Mapping[str, str], sources: Sources | None = None) -> list[Check]:
    """The generic machine rows, in CLI_SPEC order (the runtime rows come after them)."""
    sources = sources or Sources()
    return [
        check_os(sources),
        check_apparmor(sources),
        check_git(sources),
        check_folders(environ),
    ]


_ORDER = (  # CLI_SPEC § 3.2
    (Category.PROJECT, ExitCode.PROJECT),
    (Category.ENVIRONMENT, ExitCode.ENVIRONMENT),
    (Category.POLICY, ExitCode.POLICY),
)


def exit_code(checks: Sequence[Check]) -> int:
    """0 if nothing failed, else the code of the first failure in the order 4, 5, 3."""
    failed = {c.category for c in checks if c.status is Status.FAIL}
    for category, code in _ORDER:
        if category in failed:
            return int(code)
    if failed:
        return int(ExitCode.INTERNAL)
    return int(ExitCode.OK)
