"""Error categories and exit codes (ARCHITECTURE § 10, CLI_SPEC § 2).

Every error a user can see carries what happened (``message``) and what to do next (``fix``)
(NFR-USE-001). Only ``cli`` turns an error into terminal output and an exit code.
"""

import enum
import signal


class ExitCode(enum.IntEnum):
    """Process exit codes (CLI_SPEC § 2). Ending by signal n is ``128 + n``."""

    OK = 0
    INTERNAL = 1
    USAGE = 2
    POLICY = 3
    PROJECT = 4
    ENVIRONMENT = 5
    SANDBOX = 6
    REFUSED = 7
    CLEANUP = 8


def signal_exit_code(signum: int) -> int:
    """Exit code for a process ended by signal ``signum`` (129 SIGHUP, 130 SIGINT, 143 SIGTERM)."""
    return 128 + signum


class Category(enum.Enum):
    """The error categories of ARCHITECTURE § 10."""

    USAGE = "usage"
    POLICY = "policy"
    PROJECT = "project"
    ENVIRONMENT = "environment"
    REFUSED = "refused"
    SANDBOX = "sandbox"
    CLEANUP = "cleanup"
    INTERRUPTED = "interrupted"
    INTERNAL = "internal"


_EXIT_CODES: dict[Category, ExitCode] = {
    Category.USAGE: ExitCode.USAGE,
    Category.POLICY: ExitCode.POLICY,
    Category.PROJECT: ExitCode.PROJECT,
    Category.ENVIRONMENT: ExitCode.ENVIRONMENT,
    Category.REFUSED: ExitCode.REFUSED,
    Category.SANDBOX: ExitCode.SANDBOX,
    Category.CLEANUP: ExitCode.CLEANUP,
    Category.INTERNAL: ExitCode.INTERNAL,
    # INTERRUPTED has no fixed code: it is 128 + the signal number (see Interrupted).
}


class ProjectFenceError(Exception):
    """An error the user can act on. ``message`` says what happened, ``fix`` what to do next."""

    def __init__(self, message: str, fix: str, category: Category) -> None:
        if not message.strip() or not fix.strip():
            raise ValueError("a ProjectFenceError needs both a message and a fix (NFR-USE-001)")
        if category is Category.INTERRUPTED:
            raise ValueError("use Interrupted(signum) for the interrupted category")
        super().__init__(message)
        self.message = message
        self.fix = fix
        self.category = category

    @property
    def exit_code(self) -> int:
        """The exit code for this error (CLI_SPEC § 2)."""
        return _EXIT_CODES[self.category]

    def reports(self) -> list[tuple[str, str]]:
        """The (message, fix) pairs to print: one, unless a subclass gathers several problems
        that must all be reported together (POLICY_SPEC § 7)."""
        return [(self.message, self.fix)]


class Interrupted(BaseException):
    """The command was ended by a signal: SIGINT, SIGTERM or SIGHUP (exit 128 + n).

    Like ``KeyboardInterrupt``, it is not an ``Exception``: code that handles a failed step must
    never swallow it and go on (M5 review). Catch it only by name, and only with a reason.
    """

    def __init__(self, signum: int) -> None:
        self.message = f"interrupted by {signal.Signals(signum).name}"
        self.fix = "run the command again when you are ready"
        self.signum = signum
        super().__init__(self.message)

    @property
    def exit_code(self) -> int:
        return signal_exit_code(self.signum)

    def reports(self) -> list[tuple[str, str]]:
        return [(self.message, self.fix)]
