"""SIGINT, SIGTERM and SIGHUP end a command cleanly (FR-SES-003, ARCHITECTURE § 11).

``SignalGuard`` installs a handler for the three signals and restores the old handlers on exit.
- While ``armed()`` (the command's own work), the first signal raises ``Interrupted(signum)``
  where the program is. The stack unwinds normally, the CLI tears down the tracker, then prints
  the two lines and exits with 128 + n (CLI_SPEC § 2).
- At any other time (error handling, teardown, reporting), and for every signal after the first,
  the signal is only recorded in ``received``. A second Ctrl+C or a SIGTERM from the system can
  never cut a teardown short.

Handlers can only be installed from the main thread. Elsewhere the guard does nothing, and
Python's default behavior stays.
"""

import contextlib
import signal
import threading
from collections.abc import Callable, Iterator
from types import FrameType, TracebackType
from typing import Any

from projectfence.errors import Interrupted

SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

type _Handler = Callable[[int, FrameType | None], Any] | int | signal.Handlers | None


class SignalGuard:
    """Turn the three ending signals into one ``Interrupted``, only while armed."""

    def __init__(self) -> None:
        self.received: int | None = None
        self._armed = False
        self._previous: dict[int, _Handler] = {}

    def __enter__(self) -> "SignalGuard":
        if threading.current_thread() is threading.main_thread():
            for signum in SIGNALS:
                self._previous[signum] = signal.signal(signum, self._handle)
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        for signum, handler in self._previous.items():
            signal.signal(signum, handler)
        self._previous.clear()

    def _handle(self, signum: int, frame: FrameType | None) -> None:
        if self.received is not None:
            return  # only the first signal counts
        self.received = signum
        if self._armed:
            raise Interrupted(signum)

    @contextlib.contextmanager
    def armed(self) -> Iterator[None]:
        """Let the first signal interrupt the code inside this block."""
        if self.received is not None:  # a signal already arrived: do not start
            raise Interrupted(self.received)
        self._armed = True
        try:
            yield
        finally:
            self._armed = False
