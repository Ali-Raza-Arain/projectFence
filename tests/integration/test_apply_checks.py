"""T5.3: the checks before an apply (real git, prepared sessions)."""

import os
import shutil
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from projectfence.apply import (
    Blocked,
    Problem,
    changed_elsewhere,
    load_fingerprints,
    problems,
)
from projectfence.changes import Change, ChangeKind, ChangeSet, Refused
from projectfence.policy import FILE_NAME, Policy
from projectfence.system.tracker import TRACKER
from support.workspaces import Session, sample_project


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


@pytest.fixture
def session(tmp_path: Path) -> Session:
    return Session(sample_project(tmp_path), os.environ)


def _found(session: Session) -> dict[str, Refused | Blocked]:
    """The problems by path. The original must be the same afterwards, byte for byte."""
    before = _tree(session.root)
    found = problems(session.root, load_fingerprints(session.dir), session.build())
    assert _tree(session.root) == before
    return {problem.path: problem.reason for problem in found}


def _tree(root: Path) -> dict[str, tuple[int, int, bytes]]:
    out = {}
    for folder, dirs, files in os.walk(root):
        for name in [*dirs, *files]:
            path = Path(folder, name)
            info = path.lstat()
            data = b""
            if path.is_symlink():
                data = os.fsencode(os.readlink(path))
            elif path.is_file() and os.access(path, os.R_OK):
                data = path.read_bytes()
            out[str(path)] = (info.st_mode, info.st_mtime_ns, data)
    return out


def _elsewhere(session: Session) -> tuple[str, ...]:
    copied = load_fingerprints(session.dir)
    assert copied is not None
    return changed_elsewhere(session.root, copied, session.build())


def _agent_works(session: Session) -> None:
    """One change of each kind."""
    ws = session.ws
    (ws / "a.txt").write_text("agent\n")
    (ws / "gone.txt").unlink()
    (ws / "src/app.py").rename(ws / "src/main.py")
    (ws / "link").unlink()
    (ws / "link").symlink_to("run.sh")
    (ws / "new").mkdir()
    (ws / "new/file").write_text("n\n")


def test_a_fresh_change_set_has_no_problem(session: Session) -> None:
    # Covers: FR-APP-003, FR-APP-004
    _agent_works(session)
    assert _found(session) == {}
    assert _elsewhere(session) == ()


# --- Freshness ------------------------------------------------------------------------------------


def test_a_touched_file_that_changed_meanwhile_is_refused(session: Session) -> None:
    # Covers: FR-APP-003, FR-APP-010, TH-06, SC-2
    _agent_works(session)
    root = session.root
    (root / "a.txt").write_text("newer work\n")
    (root / "gone.txt").unlink()
    (root / "src/app.py").chmod(0o600)
    (root / "link").unlink()
    (root / "link").symlink_to("gone.txt")
    (root / "src/main.py").write_text("mine\n")
    (root / "new").mkdir()
    (root / "new/file").symlink_to("nowhere")  # a dangling link exists too
    assert _found(session) == {
        "a.txt": Blocked.CHANGED,
        "gone.txt": Blocked.CHANGED,
        "link": Blocked.CHANGED,
        "new/file": Blocked.EXISTS,
        "src/app.py": Blocked.CHANGED,
        "src/main.py": Blocked.EXISTS,
    }


def test_the_same_size_and_time_do_not_fool_the_check(session: Session) -> None:
    # Covers: FR-APP-003, TH-06
    (session.ws / "a.txt").write_text("agent\n")
    target = session.root / "a.txt"
    info = target.stat()
    target.write_text("two\none\n")
    os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    assert _found(session) == {"a.txt": Blocked.CHANGED}


def test_a_file_replaced_by_something_else_is_refused(session: Session) -> None:
    # Covers: FR-APP-003
    for name in ("a.txt", "run.sh", "logo.bin"):
        (session.ws / name).write_text("agent\n")
        (session.root / name).unlink()
    os.mkfifo(session.root / "a.txt")
    (session.root / "run.sh").mkdir()
    (session.root / "logo.bin").symlink_to("a.txt")
    assert _found(session) == dict.fromkeys(("a.txt", "logo.bin", "run.sh"), Blocked.CHANGED)


def test_an_uncopied_file_at_a_new_path_is_never_overwritten(tmp_path: Path) -> None:
    # Covers: FR-APP-003, N1
    root = sample_project(tmp_path)
    (root / "notes.log").write_text("mine, ignored by git\n")
    session = Session(root, os.environ)
    (session.ws / ".gitignore").write_text("")  # the agent stops ignoring it
    (session.ws / "notes.log").write_text("agent\n")
    assert _found(session) == {"notes.log": Blocked.EXISTS}


def test_changes_elsewhere_only_warn(session: Session) -> None:
    # Covers: FR-APP-005
    (session.ws / "a.txt").write_text("agent\n")
    (session.root / "run.sh").write_text("mine\n")
    (session.root / "gone.txt").unlink()
    (session.root / "brand-new.txt").write_text("mine\n")
    assert _found(session) == {}
    assert _elsewhere(session) == ("gone.txt", "run.sh")


# --- Folders, files and links that replace each other ---------------------------------------------


def test_a_file_can_become_a_folder_and_back(session: Session) -> None:
    # Covers: FR-APP-004
    ws = session.ws
    (ws / "a.txt").unlink()
    (ws / "a.txt").mkdir()
    (ws / "a.txt/in").write_text("x\n")
    shutil.rmtree(ws / "src")
    (ws / "src").write_text("now a file\n")
    assert _found(session) == {}


def test_a_folder_with_anything_else_in_it_is_not_replaced(session: Session) -> None:
    # Covers: FR-APP-003, N1
    shutil.rmtree(session.ws / "src")
    (session.ws / "src").symlink_to("a.txt")
    (session.root / "src/.env").write_text("FAKE=1\n")  # excluded, so never copied
    assert _found(session) == {"src": Blocked.EXISTS}
    (session.root / "src/.env").unlink()
    (session.root / "src/empty").mkdir()
    assert _found(session) == {"src": Blocked.EXISTS}


def test_an_empty_folder_at_a_new_path_is_in_the_way(session: Session) -> None:
    (session.ws / "fresh").write_text("x\n")
    (session.root / "fresh").mkdir()
    assert _found(session) == {"fresh": Blocked.EXISTS}


# --- Nothing outside the project ------------------------------------------------------------------


def test_a_symlinked_folder_in_the_original_is_never_written_through(
    tmp_path: Path, session: Session
) -> None:
    # Covers: FR-APP-009, NFR-SEC-005, TH-15
    outside = tmp_path / "outside"
    outside.mkdir()
    (session.root / "out-link").symlink_to(outside)
    (session.root / "in-link").symlink_to("src")
    (session.root / "file").write_text("x\n")
    for name in ("out-link", "in-link", "file"):
        (session.ws / name).mkdir()
        (session.ws / name / "evil").write_text("x\n")
    assert _found(session) == {
        f"{name}/evil": Blocked.IN_THE_WAY for name in ("file", "in-link", "out-link")
    }


def test_a_touched_file_behind_a_new_symlink_is_not_fresh(tmp_path: Path, session: Session) -> None:
    # Covers: FR-APP-009, TH-15
    (session.ws / "src/app.py").write_text("agent\n")
    (session.root / "src").rename(tmp_path / "moved")
    (session.root / "src").symlink_to(tmp_path / "moved")
    assert _found(session) == {"src/app.py": Blocked.CHANGED}


@pytest.mark.parametrize(
    "path", ["../evil", "/etc/evil", "a/../../evil", "a//b", "./a", "", ".git/hooks/x", "a/.GIT/x"]
)
def test_a_hostile_path_is_refused_whatever_the_builder_says(session: Session, path: str) -> None:
    # Covers: FR-APP-009, NFR-SEC-005, TH-15
    copied = load_fingerprints(session.dir)
    for change in (
        Change(path, ChangeKind.ADDED, new_mode="100644"),
        Change(path, ChangeKind.RENAMED, "a.txt", "100644", "100644"),
        Change("ok", ChangeKind.RENAMED, path, "100644", "100644"),
        Change(path, ChangeKind.DELETED, old_mode="100644"),
    ):
        found = problems(session.root, copied, ChangeSet((change,), (), (), "0" * 40))
        assert Problem(path, Blocked.UNSAFE) in found


def test_links_are_resolved_through_links_only_the_original_has(
    tmp_path: Path,
) -> None:
    # Covers: FR-APP-012, TH-14
    root = sample_project(tmp_path)
    (root / "ext").symlink_to(tmp_path)  # points outside, so it is not copied
    (root / "near").symlink_to("src")
    session = Session(root, os.environ)
    (session.ws / "sneaky").symlink_to("ext/id_rsa")
    (session.ws / "fine").symlink_to("near/app.py")
    (session.ws / "plain").symlink_to("/etc/passwd")
    assert _found(session) == dict.fromkeys(("plain", "sneaky"), Refused.OUTSIDE_LINK)


# --- What the change set already knew, and damaged records ----------------------------------------


def test_refusals_of_the_change_set_count(tmp_path: Path) -> None:
    # Covers: FR-APP-002, FR-APP-010, TH-07, TH-08
    session = Session(
        sample_project(tmp_path), os.environ, replace(Policy(), read_only=("locked/",))
    )
    (session.ws / "locked").mkdir()
    (session.ws / "locked/f").write_text("x\n")
    (session.ws / "a.pem").write_text("FAKE\n")
    (session.ws / FILE_NAME).write_text("version: 1\n")
    os.mkfifo(session.ws / "pipe")
    assert _found(session) == {
        FILE_NAME: Refused.POLICY_FILE,
        "a.pem": Refused.EXCLUDED,
        "locked/f": Refused.READ_ONLY,
        "pipe": Refused.SPECIAL,
    }
    (session.root / FILE_NAME).write_text("bad\n")
    copied = load_fingerprints(session.dir)
    found = problems(session.root, copied, session.build())
    assert found[0] == Problem("", Refused.BAD_POLICY) and found[0].code == "bad_policy"


@pytest.mark.parametrize(
    "text", [None, "", "[]", "{}", '{"version": 1, "files": [3]}', "[" * 99999]
)
def test_damaged_fingerprints_refuse_everything(session: Session, text: str | None) -> None:
    # Covers: FR-APP-003
    (session.ws / "a.txt").write_text("agent\n")
    path = session.dir / "fingerprints"
    path.unlink()
    if text is not None:
        path.write_text(text)
    assert load_fingerprints(session.dir) is None
    assert _found(session) == {"": Blocked.NO_FINGERPRINTS}


def test_a_changed_file_without_a_fingerprint_is_refused(session: Session) -> None:
    # Covers: FR-APP-003
    (session.ws / "a.txt").write_text("agent\n")
    copied = load_fingerprints(session.dir)
    assert copied is not None
    del copied["a.txt"]
    found = problems(session.root, copied, session.build())
    assert found == (Problem("a.txt", Blocked.UNKNOWN),)
