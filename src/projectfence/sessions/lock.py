"""The per-project lock (SESSION_SPEC § 3 step 3, FR-SES-007, T4.4).

``locks/<project-id>`` (0600) is locked with ``flock``. The kernel drops the lock when the
process ends, however it ends, so a lock can never be left behind by a crash. The descriptor is
close-on-exec, so Podman and other programs ProjectFence starts never hold it. A second ``run``
in the same project is refused with exit 7.
"""

import fcntl
import os
import re
import stat
from collections.abc import Mapping

from projectfence.errors import Category, ProjectFenceError
from projectfence.system import files, xdg
from projectfence.system.tracker import TRACKER, Tracker

LOCKS = "locks"
PROJECT_ID = re.compile(r"[0-9a-f]{64}")


class ProjectLock:
    """A held lock. ``release`` is safe to call more than once."""

    def __init__(self, fd: int) -> None:
        self._fd: int | None = fd

    @property
    def held(self) -> bool:
        return self._fd is not None

    def release(self) -> None:
        if self._fd is not None:
            fd, self._fd = self._fd, None
            os.close(fd)  # closing drops the flock


def _storage_error() -> ProjectFenceError:
    return ProjectFenceError(
        "the project lock could not be created",
        "check the permissions of ProjectFence's data folder",
        Category.ENVIRONMENT,
    )


def acquire(
    environ: Mapping[str, str], project_id: str, *, tracker: Tracker = TRACKER
) -> ProjectLock:
    """Take the project's lock without waiting; exit 7 if another session holds it."""
    if not PROJECT_ID.fullmatch(project_id):
        raise ValueError("not a project ID")
    try:
        with files.private_dir(xdg.data_home(environ), xdg.APP, LOCKS) as dir_fd:
            try:
                fd = files.create_private_file(dir_fd, project_id)
            except FileExistsError:
                flags = os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
                fd = os.open(project_id, flags, dir_fd=dir_fd)
    except OSError:
        raise _storage_error() from None
    os.set_inheritable(fd, False)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("the lock is not a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        raise ProjectFenceError(
            "another ProjectFence run or apply is busy in this project",
            "finish it in its terminal first (exit Claude Code, or answer the question),"
            " then try again",
            Category.REFUSED,
        ) from None
    except OSError:
        os.close(fd)
        raise _storage_error() from None
    lock = ProjectLock(fd)
    # Registered after it exists: a lock left by an interruption here is dropped by the kernel
    # when the process ends, so nothing can leak.
    tracker.register("project lock", lock.release)
    return lock
