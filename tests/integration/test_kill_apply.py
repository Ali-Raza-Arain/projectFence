"""T5.6: SIGKILL at every change to the disk during an apply, a restore and a discard.

After each kill, the next command must find either the old project or the new one, or a session that
says how to get the old one back.
"""

import contextlib
import functools
import io
import os
import shutil
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from projectfence.cli.apply_command import apply, restore
from projectfence.cli.discard_command import discard
from projectfence.errors import ProjectFenceError
from projectfence.sessions import records, recovery
from projectfence.sessions.records import State
from projectfence.system.tracker import TRACKER
from support.kills import Killer, Terminal, killed, start
from support.workspaces import Session, sample_project

AT_ONCE = 8

type Tree = dict[str, tuple[int, bytes]]


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


def _tree(root: Path) -> Tree:
    found = {}
    for path in root.rglob("*"):
        data = b""
        if path.is_symlink():
            data = os.fsencode(os.readlink(path))
        elif path.is_file():
            data = path.read_bytes()
        found[str(path.relative_to(root))] = (path.lstat().st_mode, data)
    return found


@dataclass(frozen=True)
class Case:
    """One copy of the session, with its own data folder and its own project."""

    environ: dict[str, str]
    root: Path
    id: str

    @property
    def folder(self) -> Path:
        return records.sessions_folder(self.environ) / self.id

    @property
    def state(self) -> State:
        return records.read(self.environ, self.id).state

    def apply(self, killer: Killer) -> None:
        streams = Terminal(), Terminal()
        stdin = Terminal("y\n", killer.arm)
        assert (
            apply(self.id, environ=self.environ, stdin=stdin, out=streams[0], err=streams[1]) == 0
        )

    def restore(self, killer: Killer) -> None:
        killer.arm()
        assert restore(self.id, environ=self.environ, stdin=io.StringIO(), err=io.StringIO()) == 0

    def discard(self, killer: Killer) -> None:
        stdin = Terminal("y\n", killer.arm)
        out, err = Terminal(), Terminal()
        options = {"environ": self.environ, "stdin": stdin, "out": out, "err": err}
        assert discard(self.id, assume_yes=False, **options) == 0  # type: ignore[arg-type]


class Cases:
    def __init__(self, tmp_path: Path) -> None:
        session = Session(sample_project(tmp_path), os.environ)
        session.record()
        ws = session.ws
        (ws / "a.txt").write_text("agent\n")
        (ws / "src/app.py").rename(ws / "src/main.py")
        (ws / "run.sh").chmod(0o755)
        (ws / "link").unlink()
        (ws / "link").symlink_to("run.sh")
        (ws / "gone.txt").unlink()
        (ws / "gone.txt").mkdir()
        (ws / "gone.txt/new").write_text("n\n")
        self._session = session
        self._tmp = tmp_path
        self.before = _tree(session.root)
        whole = self.copy("whole")
        assert not killed(start(0, whole.apply))
        self.after = _tree(whole.root)
        assert self.after != self.before and not whole.folder.exists()

    def copy(self, name: str) -> Case:
        base = self._tmp / "cases" / name
        root = base / "project"
        environ = {
            **os.environ,
            "XDG_DATA_HOME": str(base / "data"),
            "XDG_STATE_HOME": str(base / "state"),
        }
        case = Case(environ, root, self._session.id)
        shutil.copytree(self._session.root, root, symlinks=True)
        shutil.copytree(self._session.dir, case.folder, symlinks=True)
        record = records.read(environ, case.id)
        records.write(environ, replace(record, project_root=str(root)))
        return case

    def each_kill(
        self, name: str, action: Callable[[Case, Killer], None], prepare: Callable[[Case], None]
    ) -> Iterator[Case]:
        """Kill ``action`` before each of its changes, several copies at a time."""
        first = 1
        more = True
        while more:
            batch = []
            for step in range(first, first + AT_ONCE):
                case = self.copy(f"{name}-{step}")
                prepare(case)

                def run(killer: Killer, case: Case = case) -> None:
                    action(case, killer)

                batch.append((case, start(step, run)))
            first += AT_ONCE
            results = [(case, killed(pid)) for case, pid in batch]
            for case, dead in results:
                more = more and dead
                if dead:
                    yield case
                shutil.rmtree(case.environ["XDG_DATA_HOME"], ignore_errors=True)


@pytest.fixture
def cases(tmp_path: Path) -> Cases:
    return Cases(tmp_path)


def _as_is(case: Case) -> None:
    """Nothing to prepare."""


def test_a_killed_apply_is_whole_or_can_be_undone(cases: Cases) -> None:
    # Covers: FR-APP-006, FR-APP-007, FR-APP-011, NFR-REL-003, TH-22
    seen = {"unchanged": 0, "restored": 0, "applied": 0}
    for case in cases.each_kill("apply", Case.apply, _as_is):
        report = recovery.recover(case.environ)  # what the next command does first
        assert report.left == report.unreadable == []
        if not case.folder.exists():
            assert _tree(case.root) == cases.after
            seen["applied"] += 1
        elif case.state is State.APPLYING:
            assert [record.id for record in report.interrupted] == [case.id]
            assert not killed(start(0, case.restore))
            assert _tree(case.root) == cases.before and case.state is State.ENDED
            seen["restored"] += 1
        else:
            assert case.state is State.ENDED and _tree(case.root) == cases.before
            seen["unchanged"] += 1
        if case.folder.exists():
            assert not killed(start(0, case.apply))  # and it can still be applied
            assert _tree(case.root) == cases.after
    assert all(count > 5 for count in seen.values()), seen


@pytest.mark.parametrize("full", ["once", "on"])
def test_a_full_disk_at_any_step_leaves_old_or_new(cases: Cases, full: str) -> None:
    # Covers: FR-APP-006, FR-APP-007, NFR-REL-003, TH-22
    states = []

    def attempt(case: Case, killer: Killer) -> None:
        with contextlib.suppress(ProjectFenceError):  # anything else is a crash, and fails
            case.apply(killer)

    for first in range(1, 65, AT_ONCE):
        batch = []
        for step in range(first, first + AT_ONCE):
            case = cases.copy(f"full-{step}")
            batch.append((case, start(step, functools.partial(attempt, case), full)))
        for case, pid in batch:
            assert not killed(pid)
            recovery.recover(case.environ)
            state = case.state if case.folder.exists() else None
            states.append(state)
            if state is State.APPLYING:  # it could not be put back: the user was told how
                assert full == "on"
                assert not killed(start(0, case.restore))
            tree = cases.after if state is None else cases.before
            assert _tree(case.root) == tree, (case.root, state)
    assert State.ENDED in states and None in states
    assert (State.APPLYING in states) == (full == "on")


def test_a_killed_restore_can_run_again(cases: Cases) -> None:
    # Covers: FR-APP-007, NFR-REL-003, TH-22
    def half_done(case: Case) -> bool:
        return case.folder.exists() and (
            case.state is State.APPLYING and (case.root / "src/main.py").exists()
        )

    for late in range(1, 200):  # the first kill that leaves most of the new project
        case = cases.copy(f"try-{late}")
        assert killed(start(late, case.apply))
        if half_done(case):
            break

    def interrupted(case: Case) -> None:
        assert killed(start(late, case.apply)) and half_done(case)

    count = 0
    for case in cases.each_kill("restore", Case.restore, interrupted):
        count += 1
        if case.state is State.APPLYING:
            assert not killed(start(0, case.restore))
        assert case.state is State.ENDED and _tree(case.root) == cases.before
    assert count > 10


def test_a_killed_discard_never_leaves_half_a_session(cases: Cases) -> None:
    # Covers: FR-DIS-001, FR-DIS-002, NFR-REL-002
    kept = gone = 0
    for case in cases.each_kill("discard", Case.discard, _as_is):
        report = recovery.recover(case.environ)
        assert report.left == report.unreadable == []
        assert _tree(case.root) == cases.before
        if case.folder.exists():
            assert case.state is State.ENDED
            assert not killed(start(0, case.apply))  # still complete
            assert _tree(case.root) == cases.after
            kept += 1
        else:
            gone += 1
    assert kept > 0 and gone > 10
