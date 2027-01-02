"""The only place that starts external programs (golden rule 5, ARCHITECTURE § 9, NFR-SEC-004).

- Argument lists only, never a shell, and never a command string.
- A timeout on every call. The program runs in its own process group. That group is killed on a
  timeout or an interruption, and swept when the program ends, so nothing it started keeps
  running (NFR-REL-005). A program that detaches into a new session escapes this; git's
  background gc is turned off for that reason (system/git.py).
- Output is captured as bytes. stdin is empty unless ``input`` is given.
- The environment starts empty, with only ``PATH``, ``LANG`` and ``LC_ALL``. Anything else must be
  passed explicitly. The caller's environment, which can hold secrets, is never inherited.

``run_attached`` is the one exception to capturing and timeouts: it gives a program the real
terminal (FR-SBX-009, owner decision 2026-12-14, T4.1). It stays in ProjectFence's own process
group, so the terminal's keystrokes and Ctrl+C reach it, and it has no timeout: ``wait`` returns
when it ends. The environment rule is the same.

``page`` is the second exception: it feeds text to the user's pager (T5.2).

``tests/unit/test_no_shell.py`` fails the build if any other module starts a program.
"""

import contextlib
import os
import shutil
import signal
import subprocess
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError

BASE_ENV: Mapping[str, str] = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "LC_ALL": "C.UTF-8",
}


@dataclass(frozen=True)
class Result:
    """What a finished program returned. ``returncode`` is negative if a signal ended it."""

    args: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def _check_args(args: Sequence[str]) -> tuple[str, ...]:
    if isinstance(args, str | bytes) or not args:
        raise TypeError("run() needs a non-empty list of arguments, never a command string")
    if not all(isinstance(arg, str) for arg in args):
        raise TypeError("every argument must be a str")
    program = args[0]
    if "/" in program and not os.path.isabs(program):
        # A relative path would be looked up from our folder but run from ``cwd``.
        raise ValueError("the program must be a bare name (found on PATH) or an absolute path")
    return tuple(args)


def run(
    args: Sequence[str],
    *,
    timeout: float,
    env: Mapping[str, str] | None = None,
    cwd: str | Path | None = None,
    input: bytes | None = None,
    check: bool = False,
    category: Category = Category.ENVIRONMENT,
) -> Result:
    """Run ``args`` and return its ``Result``.

    - ``timeout`` (seconds) is required. When it expires, the process group is killed and a
      ``ProjectFenceError`` (``category``) is raised.
    - ``env`` adds to or replaces entries of ``BASE_ENV``; nothing else is inherited.
    - A missing program is a ``ProjectFenceError`` (environment).
    - With ``check=True``, a non-zero exit or a crash (killed by a signal) is a
      ``ProjectFenceError`` (``category``). The program's output is not put into the message,
      because it can hold workspace text; it stays in the ``Result`` for the caller.
    """
    argv = _check_args(args)
    if not timeout > 0:
        raise ValueError("timeout must be a positive number of seconds")
    environment = {**BASE_ENV, **(env or {})}
    name = os.path.basename(argv[0])
    executable = shutil.which(argv[0], path=environment.get("PATH", ""))
    if executable is None:
        raise ProjectFenceError(
            f"{name} was not found",
            f"install {name}, or check that it is on PATH",
            Category.ENVIRONMENT,
        )
    proc = subprocess.Popen(  # the one allowed call (golden rule 5)
        argv,
        executable=executable,
        stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=environment,
        cwd=cwd,
        shell=False,
        close_fds=True,
        start_new_session=True,  # its own process group, so a timeout can kill everything it made
    )
    try:
        stdout, stderr = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        proc.communicate()
        raise ProjectFenceError(
            f"{name} did not finish within {timeout:g} seconds",
            "try again; if it keeps happening, report it",
            category,
        ) from None
    except BaseException:  # Ctrl+C or anything else: leave nothing running
        _kill_group(proc)
        proc.communicate()
        raise
    _kill_group(proc)  # sweep anything the program left running in its group
    result = Result(argv, proc.returncode, stdout, stderr)
    if check and not result.ok:
        how = (
            f"was ended by signal {-result.returncode}"
            if result.returncode < 0
            else f"failed with exit code {result.returncode}"
        )
        raise ProjectFenceError(
            f"{name} {how}", "try again; if it keeps happening, report it", category
        )
    return result


class Attached:
    """A program started by ``run_attached``: ``wait`` for its exit code, or ``kill`` it."""

    def __init__(self, proc: "subprocess.Popen[bytes]") -> None:
        self._proc = proc

    @property
    def pid(self) -> int:
        return self._proc.pid

    def wait(self) -> int:
        """Block until the program ends; its exit code, negative if a signal ended it."""
        return self._proc.wait()

    def ended(self, timeout: float = 0) -> bool:
        """True if the program has ended, or ends within ``timeout`` seconds."""
        try:
            self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return True

    def kill(self, timeout: float = 10) -> None:
        """Kill the program if it still runs, and reap it. Safe to call more than once."""
        if self._proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                self._proc.kill()
            self._proc.wait(timeout=timeout)


def run_attached(
    args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
    cwd: str | Path | None = None,
) -> Attached:
    """Start ``args`` on the caller's terminal (stdin, stdout and stderr are inherited) and
    return at once. Nothing is captured and there is no timeout. ``env`` works as in ``run``."""
    argv = _check_args(args)
    environment = {**BASE_ENV, **(env or {})}
    name = os.path.basename(argv[0])
    executable = shutil.which(argv[0], path=environment.get("PATH", ""))
    if executable is None:
        raise ProjectFenceError(
            f"{name} was not found",
            f"install {name}, or check that it is on PATH",
            Category.ENVIRONMENT,
        )
    proc = subprocess.Popen(  # the second allowed call: the terminal stays attached
        argv,
        executable=executable,
        env=environment,
        cwd=cwd,
        shell=False,
        close_fds=True,
    )
    return Attached(proc)


def page(args: Sequence[str], data: bytes, *, env: Mapping[str, str] | None = None) -> None:
    """Show ``data`` in a pager on the user's terminal, and wait until it ends (T5.2).

    ``data`` is its stdin; the pager reads the keyboard from the terminal itself. While it runs,
    Ctrl+C is its own key (``less`` stops a search with it), so this process ignores SIGINT. Any
    other interruption ends the pager first, gently, so it can restore the terminal.
    """
    argv = _check_args(args)
    environment = {**BASE_ENV, **(env or {})}
    executable = shutil.which(argv[0], path=environment.get("PATH", ""))
    if executable is None:
        raise ProjectFenceError(
            "the pager was not found", "set PAGER to a program on PATH", Category.ENVIRONMENT
        )
    main_thread = threading.current_thread() is threading.main_thread()
    proc = subprocess.Popen(  # the third allowed call: stdout stays on the terminal
        argv,
        executable=executable,
        stdin=subprocess.PIPE,
        env=environment,
        shell=False,
        close_fds=True,
    )
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN) if main_thread else None
    try:
        with contextlib.suppress(BrokenPipeError):  # the user quit before reading everything
            proc.communicate(input=data)
    except BaseException:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        raise
    finally:
        if main_thread:
            signal.signal(signal.SIGINT, previous)


def _kill_group(proc: "subprocess.Popen[bytes]") -> None:
    with contextlib.suppress(ProcessLookupError):  # the group is already gone
        os.killpg(proc.pid, signal.SIGKILL)
