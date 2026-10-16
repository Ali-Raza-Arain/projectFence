"""The resource tracker (T1.7)."""

from collections.abc import Callable
from pathlib import Path

import pytest

from projectfence.system.tracker import Leftover, Tracker


def _recorder(log: list[str], name: str, fail: bool = False) -> Callable[[], None]:
    def _undo() -> None:
        log.append(name)
        if fail:
            raise PermissionError("secret path /home/someone/.env")

    return _undo


def test_teardown_runs_newest_first() -> None:
    # Covers: NFR-REL-001 (part), ARCHITECTURE § 11
    log: list[str] = []
    tracker = Tracker()
    for name in ("lock", "workspace", "sandbox"):
        tracker.register(name, _recorder(log, name))
    assert tracker.teardown() == []
    assert log == ["sandbox", "workspace", "lock"]


def test_a_failing_step_is_collected_and_the_rest_still_run() -> None:
    # Covers: NFR-REL-001 (part), CLI_SPEC § 2 (8 CLEANUP)
    log: list[str] = []
    tracker = Tracker()
    tracker.register("lock", _recorder(log, "lock"))
    tracker.register("sandbox", _recorder(log, "sandbox", fail=True))
    tracker.register("gateway", _recorder(log, "gateway"))
    leftovers = tracker.teardown()
    assert log == ["gateway", "sandbox", "lock"]
    assert leftovers == [Leftover("sandbox", "PermissionError")]  # the type, never the message


def test_teardown_is_safe_to_repeat() -> None:
    # Covers: NFR-REL-001 (part)
    log: list[str] = []
    tracker = Tracker()
    tracker.register("a", _recorder(log, "a", fail=True))
    assert len(tracker.teardown()) == 1
    assert tracker.teardown() == []
    assert log == ["a"]  # no undo ever runs twice
    assert tracker.pending() == []


def test_a_second_teardown_finishes_what_an_interrupted_one_left() -> None:
    # Covers: NFR-REL-001 (part)
    log: list[str] = []
    tracker = Tracker()
    tracker.register("a", _recorder(log, "a"))

    def _interrupted() -> None:
        log.append("b")
        raise KeyboardInterrupt  # not an Exception: stops this teardown

    tracker.register("b", _interrupted)
    tracker.register("c", _recorder(log, "c"))
    with pytest.raises(KeyboardInterrupt):
        tracker.teardown()
    assert tracker.pending() == ["a"]
    assert tracker.teardown() == []
    assert log == ["c", "b", "a"]


def test_release_keeps_a_resource() -> None:
    # Covers: ARCHITECTURE § 11 (the workspace is kept once the sandbox started)
    log: list[str] = []
    tracker = Tracker()
    tracker.register("lock", _recorder(log, "lock"))
    workspace = tracker.register("workspace", _recorder(log, "workspace"))
    tracker.register("other", _recorder(log, "other"))
    workspace.release()
    workspace.release()
    assert tracker.pending() == ["lock", "other"]
    tracker.teardown()
    assert log == ["other", "lock"]


def test_release_forgets_only_its_own_entry() -> None:
    # Covers: NFR-REL-004
    log: list[str] = []
    tracker = Tracker()
    tracker.register("same", _recorder(log, "first"))
    second = tracker.register("same", _recorder(log, "second"))
    second.release()
    tracker.teardown()
    assert log == ["first"]


def test_only_registered_resources_are_removed(tmp_path: Path) -> None:
    # Covers: NFR-REL-004
    ours = tmp_path / "ours"
    theirs = tmp_path / "theirs"
    theirs.write_text("not ProjectFence's\n")
    tracker = Tracker()
    tracker.register("our file", lambda: ours.unlink(missing_ok=True))
    ours.write_text("ours\n")
    tracker.teardown()
    assert not ours.exists()
    assert theirs.read_text() == "not ProjectFence's\n"


def test_registered_but_never_created_is_fine(tmp_path: Path) -> None:
    # Covers: CODING_STANDARDS § 4 (track before it exists)
    tracker = Tracker()
    tracker.register("never made", lambda: (tmp_path / "never").unlink(missing_ok=True))
    assert tracker.teardown() == []


def test_a_resource_needs_a_name() -> None:
    # Covers: CLI_SPEC § 2 (8 CLEANUP names what is left)
    with pytest.raises(ValueError):
        Tracker().register("", lambda: None)
