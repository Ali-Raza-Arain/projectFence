"""The resource tracker (ARCHITECTURE § 11, NFR-REL-001, NFR-REL-004).

Rules:
- Register a resource *before* the call that creates it (CODING_STANDARDS § 4, "Track before it
  exists"). A signal between the two must not leak it, so ``undo`` must treat "not there" as
  success.
- ``teardown`` undoes in reverse order. Each entry is taken off the list before its undo runs, so
  no undo runs twice, and a second ``teardown`` goes on with what is left (safe to repeat).
- A failing undo does not stop the others. Its name and exception type are collected as a
  ``Leftover`` for the cleanup report (exit 8). The message is not kept: it can hold workspace
  text.
- Only registered resources are touched (NFR-REL-004).
- ``Handle.release`` takes a resource off the list without undoing it: it was removed normally,
  or it is meant to stay (the workspace once the sandbox has started, ARCHITECTURE § 11).

``Tracker.session`` is the session the command works on, if any. The CLI writes a bug or a failed
cleanup into that session's audit log after the teardown (T6.1).

``TRACKER`` is the one process-wide tracker (CODING_STANDARDS § 2 allows this global). The CLI
tears it down after every command.
"""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class Leftover:
    """A resource whose undo failed: its name for the user, and the exception type."""

    name: str
    error: str


class _Entry:
    def __init__(self, name: str, undo: Callable[[], None]) -> None:
        self.name = name
        self.undo = undo


class Handle:
    """Returned by ``Tracker.register``."""

    def __init__(self, tracker: "Tracker", entry: _Entry) -> None:
        self._tracker = tracker
        self._entry = entry

    def release(self) -> None:
        """Forget the resource without undoing it. Safe to call more than once."""
        entries = self._tracker._entries
        for index, entry in enumerate(entries):
            if entry is self._entry:
                del entries[index]
                return


class Tracker:
    """Undo actions for the resources a command created, newest first."""

    def __init__(self) -> None:
        self._entries: list[_Entry] = []
        self.session: str | None = None

    def register(self, name: str, undo: Callable[[], None]) -> Handle:
        """Register ``undo`` for the resource ``name``, before the resource is created."""
        if not name:
            raise ValueError("a tracked resource needs a name")
        entry = _Entry(name, undo)
        self._entries.append(entry)
        return Handle(self, entry)

    def pending(self) -> list[str]:
        """Names of the resources not torn down yet, oldest first."""
        return [entry.name for entry in self._entries]

    def teardown(self) -> list[Leftover]:
        """Undo every registered resource, newest first, and return the ones that failed."""
        leftovers = []
        while self._entries:
            entry = self._entries.pop()
            try:
                entry.undo()
            except Exception as exc:  # keep going: everything else must still be removed
                leftovers.append(Leftover(entry.name, type(exc).__name__))
        return leftovers


TRACKER = Tracker()
