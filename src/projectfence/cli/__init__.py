"""Command-line entry point (CLI_SPEC).

Commands are registered as they are implemented (T1.4 onward), so the help text never lists
something that does not exist (NFR-DOC-001). Every failure ends as two lines on stderr, an
``error:`` line and a ``fix:`` line, and the exit code of CLI_SPEC § 2 (T1.3).
"""

import argparse
import contextlib
import os
import signal
import sys
import unicodedata
from typing import NoReturn

from projectfence import __version__
from projectfence.cli.crash import describe_exception, write_crash_log
from projectfence.errors import (
    Category,
    ExitCode,
    Interrupted,
    ProjectFenceError,
    signal_exit_code,
)

DESCRIPTION = (
    "Run Claude Code on a protected copy of your project. "
    "In development: no commands are implemented yet."
)
HELP_FIX = "run 'projectfence --help' to see the usage"

# Characters that can hide, fake or reorder terminal output: control characters (Cc), format
# characters such as bidi overrides (Cf), and line and paragraph separators (Zl, Zp).
_UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


class _Parser(argparse.ArgumentParser):
    """An argparse parser whose usage errors become ProjectFenceError, not argparse's output."""

    def error(self, message: str) -> NoReturn:
        raise ProjectFenceError(message=message, fix=HELP_FIX, category=Category.USAGE)


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level argument parser."""
    parser = _Parser(prog="projectfence", description=DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"projectfence {__version__}")
    return parser


def one_line(text: str) -> str:
    """Escape every character that could break the two-line message or fool the terminal.

    A backslash is escaped too, so a real newline (shown as ``\\n``) and a literal backslash-n
    (shown as ``\\\\n``) can be told apart.
    """
    return "".join(
        "\\\\"
        if ch == "\\"
        else ch.encode("unicode_escape").decode("ascii")
        if unicodedata.category(ch) in _UNSAFE_CATEGORIES
        else ch
        for ch in text
    )


def _report(message: str, fix: str) -> None:
    # If stderr is missing or closed, the exit code still tells the story.
    if sys.stderr is None:
        return
    with contextlib.suppress(OSError, ValueError):
        sys.stderr.write(f"error: {one_line(message)}\n  fix: {one_line(fix)}\n")


def _dispatch(args: argparse.Namespace) -> int:
    """Run the chosen command. No command exists yet (T1.4 adds the registry)."""
    raise ProjectFenceError(
        message="no command given",
        fix="run 'projectfence --help' to see what is available",
        category=Category.USAGE,
    )


def _run(argv: list[str]) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # only --help and --version end here; errors raise instead
        return exc.code if isinstance(exc.code, int) else ExitCode.USAGE
    return _dispatch(args)


_INTERNAL_MESSAGE = "internal error: this is a bug in ProjectFence"
_NOT_SAVED = "please report it; the details could not be saved"


def _report_internal(exc: BaseException) -> int:
    try:
        home = os.environ.get("HOME", "")
        details = f"projectfence {__version__}\n\n{describe_exception(exc, home)}"
        path = write_crash_log(details, os.environ)
    except OSError as err:
        fix = f"{_NOT_SAVED} ({err.strerror or 'unknown reason'})"
    except Exception:  # never let the crash log itself crash main()
        fix = _NOT_SAVED
    else:
        fix = f"please report it; the details were saved to {path}"
    _report(_INTERNAL_MESSAGE, fix)
    return ExitCode.INTERNAL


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


def _handle(args: list[str]) -> int:
    try:
        return _run(args)
    except ProjectFenceError as err:
        _report(err.message, err.fix)
        return err.exit_code
    except KeyboardInterrupt:
        interrupted = Interrupted(signal.SIGINT)
        _report(interrupted.message, interrupted.fix)
        return interrupted.exit_code
    except Exception as exc:  # a bug: type and code locations go only to the crash log
        return _report_internal(exc)
