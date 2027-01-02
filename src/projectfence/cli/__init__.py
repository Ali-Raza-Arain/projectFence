"""Command-line entry point (CLI_SPEC).

Commands are added to ``COMMANDS`` only once they are implemented (``registry.Command``), so the
help text never lists something that does not exist (NFR-DOC-001). Every failure ends as two
lines on stderr, an ``error:`` line and a ``fix:`` line, and the exit code of CLI_SPEC § 2.
"""

import argparse
import contextlib
import os
import signal
import sys
from typing import NoReturn

from projectfence import __version__
from projectfence.audit import AuditLog
from projectfence.cli.apply_command import APPLY
from projectfence.cli.check_command import CHECK
from projectfence.cli.crash import audit_fields, describe_exception, write_crash_log
from projectfence.cli.discard_command import DISCARD
from projectfence.cli.init_command import INIT
from projectfence.cli.list_command import LIST
from projectfence.cli.logout_command import LOGOUT
from projectfence.cli.registry import HANDLER_KEY, RECOVERS_KEY, Command, add_commands
from projectfence.cli.review_command import REVIEW
from projectfence.cli.run_command import RUN
from projectfence.cli.status_command import STATUS
from projectfence.cli.text import one_line
from projectfence.cli.update_command import UPDATE
from projectfence.errors import (
    Category,
    ExitCode,
    Interrupted,
    ProjectFenceError,
    signal_exit_code,
)
from projectfence.sessions import recovery
from projectfence.system.signals import SignalGuard
from projectfence.system.tracker import TRACKER, Leftover

__all__ = ["COMMANDS", "build_parser", "main", "one_line"]

DESCRIPTION = "Run Claude Code on a protected copy of your project."
NOTHING_YET = "In development: no commands are implemented yet."
HELP_FIX = "run 'projectfence --help' to see the usage"

# The implemented commands, in the order --help lists them.
COMMANDS: list[Command] = [INIT, CHECK, RUN, STATUS, LIST, REVIEW, APPLY, DISCARD, LOGOUT, UPDATE]


class _Parser(argparse.ArgumentParser):
    """An argparse parser whose usage errors become ProjectFenceError, not argparse's output."""

    def error(self, message: str) -> NoReturn:
        raise ProjectFenceError(message=message, fix=HELP_FIX, category=Category.USAGE)


def build_parser(commands: list[Command] | None = None) -> argparse.ArgumentParser:
    """Return the top-level parser, with ``commands`` (default: ``COMMANDS``) as subcommands."""
    commands = COMMANDS if commands is None else commands
    description = DESCRIPTION if commands else f"{DESCRIPTION} {NOTHING_YET}"
    parser = _Parser(prog="projectfence", description=description)
    parser.add_argument("--version", action="version", version=f"projectfence {__version__}")
    add_commands(parser, commands)
    return parser


def _report(message: str, fix: str) -> None:
    # If stderr is missing or closed, the exit code still tells the story.
    if sys.stderr is None:
        return
    with contextlib.suppress(OSError, ValueError):
        sys.stderr.write(f"error: {one_line(message)}\n  fix: {one_line(fix)}\n")


def _dispatch(args: argparse.Namespace) -> int:
    """Run the chosen command's handler. Without a command, it is a usage error."""
    handler = getattr(args, HANDLER_KEY, None)
    if handler is None:
        raise ProjectFenceError(
            message="no command given",
            fix="run 'projectfence --help' to see what is available",
            category=Category.USAGE,
        )
    if getattr(args, RECOVERS_KEY, False):
        _recover()
    code: int = handler(args)
    return code


def _recover() -> None:
    """Recover leftover sessions before the command (SESSION_SPEC § 2, FR-SES-004)."""
    try:
        lines = recovery.messages(recovery.recover(os.environ))
    except OSError:
        lines = ["warning: leftover sessions could not be checked"]
    if sys.stderr is not None:
        with contextlib.suppress(OSError, ValueError):
            for line in lines:
                sys.stderr.write(one_line(line) + "\n")


def _run(argv: list[str]) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # only --help and --version end here; errors raise instead
        return exc.code if isinstance(exc.code, int) else ExitCode.USAGE
    return _dispatch(args)


_INTERNAL_MESSAGE = "internal error: this is a bug in ProjectFence"
_NOT_SAVED = "please report it; the details could not be saved"


def _internal_fix(exc: BaseException) -> str:
    """Write the crash log for ``exc`` and return the ``fix:`` line that names it."""
    try:
        home = os.environ.get("HOME", "")
        details = f"projectfence {__version__}\n\n{describe_exception(exc, home)}"
        path = write_crash_log(details, os.environ)
    except OSError as err:
        return f"{_NOT_SAVED} ({err.strerror or 'unknown reason'})"
    except Exception:  # never let the crash log itself crash main()
        return _NOT_SAVED
    return f"please report it; the details were saved to {path}"


def _log_problems(bug: Exception | None, leftovers: list[Leftover]) -> None:
    """Write a bug, and what could not be removed, into the log of the command's session. The
    teardown has closed that log, so it is opened again. Best effort: the terminal says it too."""
    session, TRACKER.session = TRACKER.session, None
    if session is None or (bug is None and not leftovers):
        return
    with contextlib.suppress(Exception), AuditLog.open(session, os.environ) as log:
        if bug is not None:
            log.write("internal.error", **audit_fields(bug, os.environ.get("HOME", "")))
        for item in leftovers:
            log.write("cleanup.failed", resource=item.name, error=item.error)


def _cleanup_failure(leftovers: list[Leftover]) -> tuple[str, str]:
    names = ", ".join(leftover.name for leftover in leftovers)
    return f"cleanup failed; still there: {names}", "remove them by hand"


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its exit code (CLI_SPEC § 2). Never raises.

    Nothing escapes: if even the error handling fails, for example a second Ctrl+C while the
    crash log is written, a fixed two-line message is printed. Python then has nothing left to
    print, so no exception text ever reaches the terminal.
    """
    try:
        return _handle(sys.argv[1:] if argv is None else argv)
    except KeyboardInterrupt:
        _report("interrupted by SIGINT", "run the command again when you are ready")
        return signal_exit_code(signal.SIGINT)
    except BaseException:
        _report(_INTERNAL_MESSAGE, _NOT_SAVED)
        return ExitCode.INTERNAL


def _handle(argv: list[str]) -> int:
    """Run the command, tear down what it left, then report (CLI_SPEC § 2).

    The first error decides the exit code. If cleanup also fails, both are reported; if only
    cleanup fails, the code is 8. Signals interrupt only the command itself (``SignalGuard``),
    never the teardown or the report.
    """
    failure: tuple[list[tuple[str, str]], int] | None = None
    bug: Exception | None = None
    TRACKER.session = None
    with SignalGuard() as guard:
        try:
            with guard.armed():
                code = _run(argv)
        except (ProjectFenceError, Interrupted) as err:
            failure = (err.reports(), err.exit_code)
        except KeyboardInterrupt:  # only if the guard could not install its handlers
            interrupted = Interrupted(signal.SIGINT)
            failure = (interrupted.reports(), interrupted.exit_code)
        except Exception as exc:  # a bug: type and code locations go only to the crash log
            bug = exc
            failure = ([(_INTERNAL_MESSAGE, _internal_fix(exc))], ExitCode.INTERNAL)
        leftovers = TRACKER.teardown()
        _log_problems(bug, leftovers)
        if failure is None and guard.received is not None:  # arrived after the command ended
            late = Interrupted(guard.received)
            failure = (late.reports(), late.exit_code)
        for message, fix in failure[0] if failure is not None else []:
            _report(message, fix)
        if leftovers:
            _report(*_cleanup_failure(leftovers))
    if failure is not None:
        return failure[1]
    if leftovers and code == ExitCode.OK:
        return ExitCode.CLEANUP
    return code
